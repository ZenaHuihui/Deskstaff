import { usePerceptionStore } from '../stores/perceptionStore'
import { formatTime } from './utils'

/**
 * Global Multimodal Perception Singleton
 * ------------------------------------------------------------------
 * Mounted outside page components so Camera (1s/frame), Screen (1s/frame),
 * and Microphone (realtime PCM16 16kHz) keep running regardless of which
 * Dashboard route is active — including when the Dashboard is collapsed.
 *
 * Uses an inline Web Worker ticker to resist browser background-tab timer throttling.
 *
 * Backend WS contract (/ws/perception):
 *   JSON frames:
 *     { type: "perception.frame", channel: "camera" | "screen", ts: number, mime: "image/jpeg", width: number, height: number, data: "<base64>" }
 *     { type: "perception.audio", ts: number, sample_rate: 16000, format: "pcm16", data: "<base64>" }
 */
class PerceptionManager {
  private cameraStream: MediaStream | null = null
  private screenStream: MediaStream | null = null
  private micStream: MediaStream | null = null

  private cameraVideo: HTMLVideoElement | null = null
  private screenVideo: HTMLVideoElement | null = null
  private cameraCanvas: HTMLCanvasElement | null = null
  private screenCanvas: HTMLCanvasElement | null = null

  private audioCtx: AudioContext | null = null
  private audioSource: MediaStreamAudioSourceNode | null = null
  private audioProcessor: ScriptProcessorNode | null = null

  private ws: WebSocket | null = null
  private reconnectTimer: number | null = null
  private intentionalDisconnect = false

  private worker: Worker | null = null
  private fallbackTimer: number | null = null
  private ticking = false

  private ensureHiddenVideo(stream: MediaStream): HTMLVideoElement {
    const video = document.createElement('video')
    video.srcObject = stream
    video.muted = true
    video.playsInline = true
    video.autoplay = true
    video.play().catch(() => {})
    return video
  }

  private ensureWs() {
    const store = usePerceptionStore.getState()
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return
    }
    this.intentionalDisconnect = false
    try {
      const ws = new WebSocket(store.wsUrl)
      this.ws = ws

      ws.onopen = () => {
        usePerceptionStore.getState().setWsConnected(true)
      }

      ws.onclose = () => {
        this.ws = null
        usePerceptionStore.getState().setWsConnected(false)
        if (this.intentionalDisconnect) return
        // Reconnect gently only if at least one sensor is still active
        const s = usePerceptionStore.getState()
        if (s.camera.active || s.screen.active || s.mic.active) {
          this.reconnectTimer = window.setTimeout(() => this.ensureWs(), 2000)
        }
      }

      ws.onerror = () => {
        // onclose will handle state/retry
      }
    } catch {
      usePerceptionStore.getState().setWsConnected(false)
    }
  }

  private sendJson(payload: Record<string, unknown>): number {
    const text = JSON.stringify(payload)
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(text)
    }
    return text.length
  }

  private startTicker() {
    if (this.ticking) return
    this.ticking = true
    const intervalMs = usePerceptionStore.getState().intervalMs

    try {
      const blob = new Blob(
        [
          `let id = null;
           self.onmessage = (e) => {
             if (e.data.cmd === 'start') {
               if (id) clearInterval(id);
               id = setInterval(() => self.postMessage('tick'), e.data.ms);
             } else if (e.data.cmd === 'stop') {
               if (id) clearInterval(id);
               id = null;
             }
           };`,
        ],
        { type: 'application/javascript' },
      )
      const url = URL.createObjectURL(blob)
      this.worker = new Worker(url)
      URL.revokeObjectURL(url)
      this.worker.onmessage = () => this.captureFrameTick()
      this.worker.postMessage({ cmd: 'start', ms: intervalMs })
    } catch {
      this.fallbackTimer = window.setInterval(() => this.captureFrameTick(), intervalMs)
    }
  }

  private stopTickerIfIdle() {
    const s = usePerceptionStore.getState()
    if (s.camera.active || s.screen.active) return
    this.ticking = false
    if (this.worker) {
      this.worker.postMessage({ cmd: 'stop' })
      this.worker.terminate()
      this.worker = null
    }
    if (this.fallbackTimer) {
      window.clearInterval(this.fallbackTimer)
      this.fallbackTimer = null
    }
  }

  public updateInterval(ms: number) {
    usePerceptionStore.getState().setIntervalMs(ms)
    if (this.worker) {
      this.worker.postMessage({ cmd: 'start', ms })
    } else if (this.fallbackTimer) {
      window.clearInterval(this.fallbackTimer)
      this.fallbackTimer = window.setInterval(() => this.captureFrameTick(), ms)
    }
  }

  private grabJpeg(
    video: HTMLVideoElement | null,
    canvasRef: 'camera' | 'screen',
    maxWidth: number,
    quality: number,
  ): { dataUrl: string; base64: string; width: number; height: number } | null {
    if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return null
    const scale = Math.min(1, maxWidth / video.videoWidth)
    const width = Math.max(1, Math.round(video.videoWidth * scale))
    const height = Math.max(1, Math.round(video.videoHeight * scale))

    let canvas = canvasRef === 'camera' ? this.cameraCanvas : this.screenCanvas
    if (!canvas) {
      canvas = document.createElement('canvas')
      if (canvasRef === 'camera') this.cameraCanvas = canvas
      else this.screenCanvas = canvas
    }
    if (canvas.width !== width) canvas.width = width
    if (canvas.height !== height) canvas.height = height

    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    ctx.drawImage(video, 0, 0, width, height)
    const dataUrl = canvas.toDataURL('image/jpeg', quality)
    const base64 = dataUrl.split(',')[1] || ''
    return { dataUrl, base64, width, height }
  }

  private captureFrameTick() {
    const store = usePerceptionStore.getState()
    if (store.pausedAll) return

    const nowTs = Date.now()
    const timeLabel = formatTime()

    if (store.camera.active && this.cameraVideo) {
      const frame = this.grabJpeg(this.cameraVideo, 'camera', 640, 0.65)
      if (frame) {
        const bytes = this.sendJson({
          type: 'perception.frame',
          channel: 'camera',
          ts: nowTs,
          mime: 'image/jpeg',
          width: frame.width,
          height: frame.height,
          data: frame.base64,
        })
        store.patchCamera({
          framesSent: store.camera.framesSent + 1,
          bytesSent: store.camera.bytesSent + bytes,
          lastSentAt: timeLabel,
          previewUrl: frame.dataUrl,
        })
      }
    }

    if (store.screen.active && this.screenVideo) {
      const frame = this.grabJpeg(this.screenVideo, 'screen', 1280, 0.6)
      if (frame) {
        const bytes = this.sendJson({
          type: 'perception.frame',
          channel: 'screen',
          ts: nowTs,
          mime: 'image/jpeg',
          width: frame.width,
          height: frame.height,
          data: frame.base64,
        })
        store.patchScreen({
          framesSent: store.screen.framesSent + 1,
          bytesSent: store.screen.bytesSent + bytes,
          lastSentAt: timeLabel,
          previewUrl: frame.dataUrl,
        })
      }
    }
  }

  async enableCamera(): Promise<boolean> {
    const store = usePerceptionStore.getState()
    if (!navigator.mediaDevices?.getUserMedia) {
      store.patchCamera({ permission: 'error', lastError: '当前环境不支持摄像头接口' })
      return false
    }
    store.patchCamera({ permission: 'requesting', lastError: null })
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
        audio: false,
      })
      this.cameraStream = stream
      this.cameraVideo = this.ensureHiddenVideo(stream)
      stream.getVideoTracks()[0]?.addEventListener('ended', () => this.disableCamera())

      store.patchCamera({ permission: 'granted', active: true, lastError: null })
      this.ensureWs()
      this.startTicker()
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '摄像头授权被拒绝'
      store.patchCamera({
        permission: msg.toLowerCase().includes('denied') || msg.toLowerCase().includes('permission') ? 'denied' : 'error',
        active: false,
        lastError: msg,
      })
      return false
    }
  }

  disableCamera() {
    this.cameraStream?.getTracks().forEach((t) => t.stop())
    this.cameraStream = null
    this.cameraVideo = null
    usePerceptionStore.getState().patchCamera({ active: false, previewUrl: null })
    this.stopTickerIfIdle()
    this.maybeCloseWs()
  }

  async enableScreen(): Promise<boolean> {
    const store = usePerceptionStore.getState()
    if (!navigator.mediaDevices?.getDisplayMedia) {
      store.patchScreen({ permission: 'error', lastError: '当前环境不支持桌面采集接口' })
      return false
    }
    store.patchScreen({ permission: 'requesting', lastError: null })
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 2, max: 5 } },
        audio: false,
      })
      this.screenStream = stream
      this.screenVideo = this.ensureHiddenVideo(stream)
      stream.getVideoTracks()[0]?.addEventListener('ended', () => this.disableScreen())

      store.patchScreen({ permission: 'granted', active: true, lastError: null })
      this.ensureWs()
      this.startTicker()
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '桌面共享授权已取消'
      store.patchScreen({
        permission: msg.toLowerCase().includes('denied') || msg.toLowerCase().includes('permission') ? 'denied' : 'error',
        active: false,
        lastError: msg,
      })
      return false
    }
  }

  disableScreen() {
    this.screenStream?.getTracks().forEach((t) => t.stop())
    this.screenStream = null
    this.screenVideo = null
    usePerceptionStore.getState().patchScreen({ active: false, previewUrl: null })
    this.stopTickerIfIdle()
    this.maybeCloseWs()
  }

  async enableMic(): Promise<boolean> {
    const store = usePerceptionStore.getState()
    if (!navigator.mediaDevices?.getUserMedia) {
      store.patchMic({ permission: 'error', lastError: '当前环境不支持麦克风接口' })
      return false
    }
    store.patchMic({ permission: 'requesting', lastError: null })
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      })
      this.micStream = stream
      stream.getAudioTracks()[0]?.addEventListener('ended', () => this.disableMic())

      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      const ctx = new AudioCtx({ sampleRate: 16000 })
      const source = ctx.createMediaStreamSource(stream)
      const processor = ctx.createScriptProcessor(4096, 1, 1)

      let lastUiEmit = 0
      processor.onaudioprocess = (event) => {
        const s = usePerceptionStore.getState()
        if (s.pausedAll || !s.mic.active) return

        const floatData = event.inputBuffer.getChannelData(0)
        let sumSq = 0
        const pcm16 = new Int16Array(floatData.length)
        for (let i = 0; i < floatData.length; i++) {
          const sample = Math.max(-1, Math.min(1, floatData[i]))
          sumSq += sample * sample
          pcm16[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff
        }
        const rms = Math.min(1, Math.sqrt(sumSq / floatData.length) * 3.2)

        // Encode PCM16 chunk to base64
        const bytesView = new Uint8Array(pcm16.buffer)
        let bin = ''
        for (let i = 0; i < bytesView.byteLength; i++) {
          bin += String.fromCharCode(bytesView[i])
        }
        const b64 = btoa(bin)

        const sentLen = this.sendJson({
          type: 'perception.audio',
          ts: Date.now(),
          sample_rate: ctx.sampleRate || 16000,
          format: 'pcm16',
          data: b64,
        })

        const now = performance.now()
        if (now - lastUiEmit > 90) {
          lastUiEmit = now
          s.patchMic({
            level: rms,
            chunksSent: s.mic.chunksSent + 1,
            framesSent: s.mic.framesSent + 1,
            bytesSent: s.mic.bytesSent + sentLen,
            lastSentAt: formatTime(),
          })
        }
      }

      source.connect(processor)
      processor.connect(ctx.destination)

      this.audioCtx = ctx
      this.audioSource = source
      this.audioProcessor = processor

      store.patchMic({ permission: 'granted', active: true, lastError: null, level: 0 })
      this.ensureWs()
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '麦克风授权被拒绝'
      store.patchMic({
        permission: msg.toLowerCase().includes('denied') || msg.toLowerCase().includes('permission') ? 'denied' : 'error',
        active: false,
        lastError: msg,
        level: 0,
      })
      return false
    }
  }

  disableMic() {
    this.audioProcessor?.disconnect()
    this.audioSource?.disconnect()
    this.audioCtx?.close().catch(() => {})
    this.audioProcessor = null
    this.audioSource = null
    this.audioCtx = null

    this.micStream?.getTracks().forEach((t) => t.stop())
    this.micStream = null
    usePerceptionStore.getState().patchMic({ active: false, level: 0 })
    this.maybeCloseWs()
  }

  async enableAll() {
    await this.enableCamera()
    await this.enableScreen()
    await this.enableMic()
  }

  disableAll() {
    this.disableCamera()
    this.disableScreen()
    this.disableMic()
  }

  private maybeCloseWs() {
    const s = usePerceptionStore.getState()
    if (!s.camera.active && !s.screen.active && !s.mic.active) {
      this.intentionalDisconnect = true
      if (this.reconnectTimer) {
        window.clearTimeout(this.reconnectTimer)
        this.reconnectTimer = null
      }
      this.ws?.close()
      this.ws = null
      s.setWsConnected(false)
    }
  }
}

export const perceptionManager = new PerceptionManager()
