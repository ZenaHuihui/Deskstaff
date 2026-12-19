import { SpeechBoundary } from './speech'
import { encodeIma, decodeIma } from './ima'
import { usePerceptionStore } from '../stores/perceptionStore'
import { formatTime } from './utils'

import { useAppStore } from '../stores/appStore'
import { useSessionStore } from '../stores/sessionStore'
import { usePetStore } from '../stores/petStore'
import type { PersonaTraitsVector } from '../types'
import { toPersonality } from './stream'

// Visual channels preview locally. The microphone owns a single continuous N1X
// session. Each push contains exactly one second of 16 kHz mono PCM16.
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
  private boundary = new SpeechBoundary()
  private connectingAudio: Int16Array[] = []
  private samples = new Int16Array(16000)
  private compressed = false
  private filled = 0
  private pending = 0
  private spokenId = ''
  private playAt = 0
  private extra = ''
  private screenshotUrl = ''
  private styleRevision = 0
  private lastConfirmed = 0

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
    if (!store.mic.active || this.ws) return
    const socket = new WebSocket(store.wsUrl)
    this.ws = socket
    const fail = (reason: string) => {
      if (this.ws !== socket) return
      useAppStore.getState().pushToast({message:reason, variant:'warn'})
      usePerceptionStore.getState().patchMic({lastError:reason})
      this.disableMic()
    }
    socket.onopen = () => {
      const persona = useAppStore.getState().hiredPersona
      if (this.ws !== socket || !persona) return fail('请先选择角色')
      socket.send(JSON.stringify({op:'start',mode:'duplex',continuous:true,codec:'ima4',personality:toPersonality(persona.traits)}))
    }
    socket.onclose = () => fail('通话连接已关闭，请重新开启语音')
    socket.onerror = () => fail('无法连接 N1X 实时服务')
    socket.onmessage = ({data}) => {
      if (socket !== this.ws) return
      const e = JSON.parse(data)
      const chat = useSessionStore.getState()
      const pet = usePetStore.getState()
      if (e.event === 'busy') return fail('模型正忙，请稍后重新开启语音')
      if (e.event === 'error' || e.event === 'personality_error') return fail(e.message)
      if (e.event === 'ready') {
        this.compressed = e.codec === 'ima4'
        store.setWsConnected(true)
        for (const chunk of this.connectingAudio) this.feed(chunk)
        this.connectingAudio = []
        pet.setState('listening')
        const traits = useAppStore.getState().hiredPersona?.traits
        if (traits && Object.entries(toPersonality(traits)).some(([key, value]) => e.personality?.[key] !== value)) {
          this.updateProfile(traits)
        }
      }
      if (e.event === 'personality_updated') {
        this.styleRevision = e.revision
        useAppStore.getState().pushToast({message:'通话已同步人格 v' + e.revision})
      }
      if (e.event !== 'ack') return
      this.pending = Math.max(0, this.pending - 1)
      if (e.revision === this.styleRevision && e.revision > this.lastConfirmed && e.revision_steps > 0) {
        this.lastConfirmed = e.revision
        useAppStore.getState().pushToast({message:'人格 v' + e.revision + ' 已实际注入'})
      }
      if (e.text) {
        if (!this.spokenId) this.spokenId = chat.appendMessage({role:'assistant', content:'', source:'local'})
        chat.appendDelta(this.spokenId, e.text)
        pet.setState('speaking')
      }
      if ((e.adpcm || e.pcm) && this.audioCtx) {
        const bytes = Uint8Array.from(atob(e.adpcm || e.pcm), c => c.charCodeAt(0))
        const pcm = e.adpcm ? decodeIma(bytes) : new Int16Array(bytes.buffer)
        const ctx = this.audioCtx
        const audio = ctx.createBuffer(1, pcm.length, e.rate || 24000)
        const floats = audio.getChannelData(0)
        for (let i = 0; i < pcm.length; i++) floats[i] = pcm[i] / 32768
        const node = ctx.createBufferSource()
        node.buffer = audio
        node.connect(ctx.destination)
        this.playAt = Math.max(this.playAt, ctx.currentTime + 0.06)
        node.start(this.playAt)
        this.playAt += audio.duration
      }
      if (e.end) {
        this.spokenId = ''
        pet.setState('listening')
      }
    }
  }

  updateProfile(traits: PersonaTraitsVector) {
    if (this.ws?.readyState === WebSocket.OPEN && usePerceptionStore.getState().wsConnected)
      this.ws.send(JSON.stringify({op:'set_personality',personality:toPersonality(traits)}))
  }

  supplement(text: string, screenshot = false) {
    if (usePerceptionStore.getState().pausedAll || !usePerceptionStore.getState().wsConnected || this.extra || text.length > 512) return false
    if (screenshot) this.screenshotUrl = usePerceptionStore.getState().screen.previewUrl || ''
    this.extra = text
    return true
  }

  private feed(pcm: Int16Array) {
    const s = usePerceptionStore.getState()
    if (!this.ws) return 0
    if (!s.wsConnected) {
      // Do not clip the opening words during the WS and GPU handshake.
      this.connectingAudio.push(pcm)
      if (this.connectingAudio.length > 32) this.connectingAudio.shift()
      return 0
    }
    if (this.ws.readyState !== WebSocket.OPEN) return 0
    let sent = 0
    for (let pos = 0; pos < pcm.length;) {
      const count = Math.min(320 - this.filled % 320, pcm.length - pos)
      this.samples.set(pcm.subarray(pos, pos+count), this.filled)
      this.filled += count
      pos += count
      if (this.filled % 320) continue
      this.boundary.observe(this.samples.subarray(this.filled - 320, this.filled))
      const release = this.pending < 2 && this.boundary.endOfPhrase(this.filled)
      if (this.filled < 16000 && !release && !(this.extra && this.pending < 2)) continue
      this.samples.fill(0, this.filled)
      this.filled = 0
      if (this.pending >= 3 || this.ws.bufferedAmount > 300000) {
        s.patchMic({lastError:'推理积压，已跳过一段声音'})
        continue
      }
      const raw = this.compressed ? encodeIma(this.samples) : new Uint8Array(this.samples.buffer)
      const image = this.screenshotUrl || (s.screen.active && s.screen.previewUrl) || (s.camera.active && s.camera.previewUrl)
      const payload = JSON.stringify({op:'push', [this.compressed ? 'adpcm' : 'pcm']:btoa(String.fromCharCode(...raw)),
        user_speaking: !this.extra && this.boundary.speaking,
        jpeg:image ? image.split(',')[1] : undefined, text:this.extra})
      this.extra = this.screenshotUrl = ''
      this.ws.send(payload)
      this.pending++
      sent += payload.length
    }
    return sent
  }

  async screenshot() {
    if (usePerceptionStore.getState().pausedAll) return false
    if (!this.screenStream && !await this.enableScreen()) return false
    for (let i=0; i<25; i++) {
      this.captureFrameTick()
      if (usePerceptionStore.getState().screen.previewUrl) return true
      await new Promise(r=>setTimeout(r,80))
    }
    return false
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

    const timeLabel = formatTime()

    if (store.camera.active && this.cameraVideo) {
      const frame = this.grabJpeg(this.cameraVideo, 'camera', 640, 0.65)
      if (frame) {
        const bytes = frame.base64.length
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
        const bytes = frame.base64.length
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
    if (store.mic.active || this.micStream) return true
    if (store.mic.permission === 'requesting') return false
    if (store.pausedAll) {
      useAppStore.getState().pushToast({message:'感知已暂停，请在设置中恢复后再开麦',variant:'warn'})
      return false
    }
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
      this.audioCtx = ctx
      if (ctx.sampleRate !== 16000) throw new Error('浏览器不支持 16 kHz 采集')
      await ctx.resume()
      const source = ctx.createMediaStreamSource(stream)
      const processor = ctx.createScriptProcessor(1024, 1, 1)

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

        const sentLen = this.feed(pcm16)

        const now = performance.now()
        if (sentLen || now - lastUiEmit > 90) {
          lastUiEmit = now
          s.patchMic({
            level: rms,
            chunksSent: s.mic.chunksSent + Number(sentLen > 0),
            framesSent: s.mic.framesSent + Number(sentLen > 0),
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
      this.disableMic()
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
    if (s.mic.active) return
    const socket = this.ws
    this.ws = null
    this.boundary = new SpeechBoundary()
    this.connectingAudio = []
    this.compressed = false
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({op:'cancel'}))
    socket?.close()
    this.filled = this.pending = this.playAt = this.styleRevision = this.lastConfirmed = 0
    this.spokenId = this.extra = this.screenshotUrl = ''
    s.setWsConnected(false)
    if (socket) usePetStore.getState().setState('idle')
  }
}

export const perceptionManager = new PerceptionManager()
