import { SpeechPlayout } from './playout'
import { ReplyWatch } from './replyWatch'
import { LiveUplink, type Block, type VisionSource } from './liveUplink'
import { composeVision, visualTurn, wantsScreen, type Picture } from './liveVision'
import { idle } from './idle'
import { api } from './api'
import { SpeechBoundary, Utterance, withFacts } from './speech'
import { encodeIma, decodeIma } from './ima'
import { usePerceptionStore } from '../stores/perceptionStore'
import { formatTime } from './utils'

import { useAppStore } from '../stores/appStore'
import { useSessionStore } from '../stores/sessionStore'
import { usePetStore } from '../stores/petStore'
import type { PersonaTraitsVector } from '../types'
import { matchesProfile, toPersonality } from './stream'

const publicN1x = import.meta.env.VITE_PUBLIC_N1X === '1'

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
  private utterance = new Utterance()
  private captureGeneration = ''
  private reply = new ReplyWatch()
  private uplink = new LiveUplink()
  private pump = 0
  private voiced = false
  private waitingForInput = true
  private composite: HTMLCanvasElement | null = null
  private lastImageAt = -Infinity
  private warned = false
  private sentProfile = ''
  private boundary = new SpeechBoundary()
  private connectingAudio: Int16Array[] = []
  private samples = new Int16Array(16000)
  private compressed = false
  private filled = 0
  private spokenId = ''
  private playback = new SpeechPlayout()
  private extra = ''
  private screenshotUrl = ''
  private styleRevision = 0
  private lastConfirmed = -1
  private awaitingProfiles: string[] = []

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
      this.sentProfile = JSON.stringify(toPersonality(persona.traits))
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
        if (!matchesProfile(this.sentProfile, e.personality)) return fail('初始人格向量与模型回执不符')
        useSessionStore.setState({lastInference:'向量已同步，等待生成'})
        this.compressed = e.codec === 'ima4'
        store.setWsConnected(true)
        this.pump = window.setInterval(()=>this.drain(socket),80)
        pet.setState('listening')
        const traits = useAppStore.getState().hiredPersona?.traits
        if (traits && Object.entries(toPersonality(traits)).some(([key, value]) => e.personality?.[key] !== value)) {
          this.sentProfile = ''
          this.updateProfile(traits)
        }
        for (const chunk of this.connectingAudio) this.feed(chunk)
        this.connectingAudio = []
      }
      if (e.event === 'personality_updated') {
        const expected = this.awaitingProfiles.shift()
        if (!expected || !matchesProfile(expected, e.personality) || e.revision !== this.styleRevision + 1)
          return fail('人格向量与模型回执不符，请重新连接')
        this.styleRevision = e.revision
        if (this.awaitingProfiles.length) return
        useSessionStore.setState({lastInference:'向量 v' + e.revision + ' 已同步，等待生成'})
        useAppStore.getState().pushToast({message:'通话已同步人格 v' + e.revision})
      }
      if (e.event !== 'ack') return
      const receipt = this.uplink.ack(performance.now())
      if (receipt?.source) this.confirmPicture(receipt.source,receipt.bytes)
      this.reply.ack(receipt?.replyId, e.text, e.listen, e.end)
      this.playback.observe(e.listen, e.end)
      if (!this.awaitingProfiles.length && e.revision === this.styleRevision && e.revision_steps > 0) {
        useSessionStore.setState({lastInference:'向量 v' + e.revision + ' · 已注入 ' + e.revision_steps + ' 次'})
      }
      if (!this.awaitingProfiles.length && e.revision === this.styleRevision && e.revision > this.lastConfirmed && e.revision_steps > 0) {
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
        node.start(this.playback.schedule(ctx.currentTime, audio.duration))
      }
      if (e.end) {
        this.waitingForInput = !this.reply.active
        this.spokenId = ''
        pet.setState('listening')
      }
      this.drain(socket)
    }
  }

  updateProfile(traits: PersonaTraitsVector) {
    const personality = toPersonality(traits)
    const signature = JSON.stringify(personality)
    if (this.ws?.readyState === WebSocket.OPEN && usePerceptionStore.getState().wsConnected && signature !== this.sentProfile) {
      this.awaitingProfiles.push(signature)
      useSessionStore.setState({lastInference:'正在同步向量'})
      this.ws.send(JSON.stringify({op:'set_personality',personality}))
      this.sentProfile = signature
    }
  }

  canInitiate() {
    return !this.playback.active && !this.reply.active && !!this.ws && this.ws.readyState===WebSocket.OPEN && !this.boundary.speaking &&
      !this.voiced && !this.extra && !this.spokenId && this.uplink.queued===0 &&
      !!this.audioCtx && this.audioCtx.currentTime >= this.playback.until
  }

  initiate() {
    if (!this.canInitiate() || !this.ws || this.uplink.inflight>=2 || this.ws.bufferedAmount>12000) return false
    const text='请用一句话问问我今天过得怎么样？'
    // An internal turn on the existing connection. Never pass this through
    // supplement/ASR, memory extraction, or user-driven personality learning.
    const audio = this.compressed ? {silence:true} : {pcm:btoa('\x00'.repeat(32000))}
    const block: Block = {speech:false, final:true, ready:true, deadline:0, text,
      audio:{op:'push',...audio,user_speaking:false,initiate:true}}
    this.waitingForInput = false
    this.uplink.add(block)
    this.drain(this.ws)
    return true
  }

  supplement(text: string, screenshot = false) {
    if (usePerceptionStore.getState().pausedAll || !usePerceptionStore.getState().wsConnected || this.extra || text.length > 512) return false
    if (screenshot) {
      this.screenshotUrl = this.picture(true,false,true)?.url || ''
      if (!this.screenshotUrl) return false
    }
    this.reply.cancel()
    this.extra = text
    return true
  }

  private async enrich(socket: WebSocket, kind: 'voice'|'supplement', value: string) {
    const empty = {facts: [] as string[], transcript: ''}
    const app = useAppStore.getState()
    const profile = app.profile
    if (!profile || !(profile.learning || profile.call_memory) || !value) return empty
    const result = await api.interact(profile.generation, kind, value)
    const latest = useAppStore.getState().profile
    if (latest?.generation !== profile.generation) return empty
    if (!result) {
      if (!this.warned && this.ws === socket) {
        app.pushToast({message:'通话仍在继续，转写或记忆服务未就绪', variant:'warn'})
        this.warned = true
      }
      return empty
    }
    app.acceptProfile(result.profile)
    if (this.ws !== socket) return empty
    if (result.retrieval === 'local' && !result.hits?.length && !this.warned) {
      app.pushToast({message:'向量检索超时或繁忙，本地未匹配到记忆', variant:'warn'})
      this.warned = true
    }
    if (result.warning) app.pushToast({message:result.warning, variant:'warn'})
    if (result.transcript) {
      useSessionStore.getState().appendMessage({role:'user', content:result.transcript})
    }
    if (result.saved) app.pushToast({message:'已记入长期记忆，可在记忆页核对'})
    const current = useAppStore.getState().profile
    if (current && current.generation === profile.generation) this.updateProfile(current.traits_vector)
    return {facts: result.hits?.map(hit => hit.content) || [], transcript: result.transcript || ''}
  }

  private enqueue(socket: WebSocket, audio: Record<string,unknown>, text: string, phrase: string, voiced: boolean, release: boolean) {
    const generation = useAppStore.getState().profile?.generation
    const lookups: Promise<{facts:string[], transcript:string}>[] = []
    if (text) lookups.push(this.enrich(socket, 'supplement', text))
    if (phrase) lookups.push(this.enrich(socket, 'voice', phrase))
    const now = performance.now()
    const block: Block = {
      audio, text, generation, screenshot:this.screenshotUrl, speech:voiced,
      final:release || !!text, ready:!lookups.length,
      deadline:now + (this.uplink.constrained(now, socket.bufferedAmount) ? 400 : publicN1x ? 1350 : 1000),
    }
    if ((phrase || text) && !audio.user_speaking) block.replyId = this.reply.begin(generation, text)
    // Freeze the screen the user was asking about before the optional ASR lookup.
    // Store only in the bounded outgoing queue. Do not transmit a stale shared track.
    if (release && phrase && this.screenStream && !block.screenshot) {
      block.screenAtEnd = this.picture(true, false, true)?.url
      block.screenTrack = this.screenStream.getVideoTracks()[0]
    }
    if (!this.uplink.add(block)) {
      usePerceptionStore.getState().patchMic({lastError:'网络持续拥塞，部分语音未送达，请重复上一句'})
    }
    // Run ASR and retrieval in parallel with the previous push. A late
    // result can still update memory, but never becomes a later turn's text.
    if (lookups.length) void Promise.all(lookups).then(result => {
      if (socket !== this.ws) return
      const transcript = result.find(item=>item.transcript)?.transcript
      if (block.replyId && transcript) this.reply.transcript(block.replyId, transcript)
      if (performance.now() > block.deadline) return
      block.facts = [...new Set(result.flatMap(item=>item.facts))]
      block.transcript = transcript
    }).catch(()=>{}).finally(()=>{
      block.ready = true
      this.drain(socket)
    })
    this.drain(socket)
  }

  private drain(socket: WebSocket) {
    if (this.ws !== socket || socket.readyState !== WebSocket.OPEN) return
    const s = usePerceptionStore.getState()
    if (s.pausedAll) return
    const now = performance.now()
    if (this.uplink.stalled(now)) {
      const message = '实时连接已超过 10 秒没有响应，请重新开启语音'
      s.patchMic({lastError:message})
      useAppStore.getState().pushToast({message,variant:'warn'})
      this.disableMic()
      return
    }
    if (!this.playback.active && this.reply.active && !this.uplink.inflight && !this.uplink.queued && !this.extra &&
        !this.voiced && !this.boundary.speaking && !this.spokenId && socket.bufferedAmount < 12000 &&
        this.audioCtx && this.audioCtx.currentTime >= this.playback.until) {
      const generation = useAppStore.getState().profile?.generation
      const action = this.reply.poll(now,generation)
      if (action?.failed) {
        this.waitingForInput = true
        const message = '本轮没有收到有效回答，请重说一次或重新开启语音'
        useSessionStore.setState({lastInference:message})
        useAppStore.getState().pushToast({message,variant:'warn'})
      } else if (action) {
        // Reuse the existing socket and vector. Never run memory or learning twice.
        const silence = this.compressed ? {silence:true} : {pcm:btoa('\x00'.repeat(32000))}
        this.uplink.add({speech:false,final:true,ready:true,deadline:0,replyId:action.id,generation,
          text:action.text,audio:{op:'push',...silence,user_speaking:false,initiate:true}})
        this.waitingForInput = false
        useSessionStore.setState({lastInference:'没有收到回答，正在重试一次'})
      }
    }
    let block = this.uplink.next(now,socket.bufferedAmount)
    const quiet = !this.extra && !this.voiced && !this.boundary.speaking
    if (!block && !this.uplink.queued && quiet && this.audioCtx?.state === 'running' &&
        socket.bufferedAmount < 12000 && this.playback.needsAudio(this.audioCtx.currentTime,this.uplink.inflight)) {
      // Continue only a turn the model already started. If its last packet
      // crosses this one, the engine holds the listen state after the end.
      const silence = this.compressed ? {silence:true} : {pcm:btoa('\x00'.repeat(32000))}
      block = {speech:false,final:false,ready:true,deadline:0,text:'',
        audio:{op:'push',...silence,user_speaking:true}}
    }
    if (!block) return
    const constrained = this.uplink.constrained(now,socket.bufferedAmount)
    const due = now - this.lastImageAt >= Math.max(s.intervalMs - 90, constrained ? 2300 : 0)
    let picture: Picture | undefined
    if (block.screenshot) picture = {source:'screen',url:block.screenshot}
    else if (wantsScreen(block.text || block.transcript || '')) {
      const track = this.screenStream?.getVideoTracks()[0]
      if (block.screenAtEnd && track && track === block.screenTrack && track.readyState === 'live' && !track.muted && track.enabled) {
        picture = {source:'screen',url:block.screenAtEnd}
      } else if (!block.screenTrack) picture = this.picture(true,false,true)
    }
    else if (block.final || (block.speech && !constrained) || (!this.playback.active && due)) picture = this.picture(true,constrained)
    const facts = block.generation === useAppStore.getState().profile?.generation ? block.facts || [] : []
    const visual = visualTurn(block.text,block.transcript || '',picture?.source)
    const text = visual?.text ?? withFacts(block.text,facts,block.transcript)
    const jpeg = picture?.url.split(',')[1]
    const audio = {...block.audio}
    if (visual?.missing) {
      this.reply.cancel()
      delete audio.initiate
      this.waitingForInput = true
      audio.user_speaking = true
      useAppStore.getState().pushToast({message:'没有收到共享屏幕，请检查共享窗口后重试',variant:'warn'})
    } else if (visual && text && audio.silence === true && !audio.user_speaking) {
      // Only request an explicit response on a silent, typed visual turn.
      audio.initiate = true
    }
    const data = JSON.stringify({...audio,text,jpeg})
    try { socket.send(data) } catch {
      s.patchMic({lastError:'本段音频发送失败'})
      this.disableMic()
      return
    }
    if (picture) this.lastImageAt = now
    if (block.replyId) this.reply.sent(block.replyId,now)
    this.uplink.track({replyId:block.replyId,sent:now, source:picture?.source, bytes:jpeg?.length || 0})
    s.patchMic({chunksSent:s.mic.chunksSent+1,framesSent:s.mic.framesSent+1,
      bytesSent:s.mic.bytesSent+data.length,lastSentAt:formatTime()})
    if (visual === undefined && text !== block.text) useAppStore.getState().pushToast({message:'本轮已附带长期记忆'})
  }

  picture(live = false, constrained = false, screenOnly = false): Picture | undefined {
    const s = usePerceptionStore.getState()
    if (s.pausedAll || (!s.camera.active && !s.screen.active)) return
    this.composite ??= document.createElement('canvas')
    try {
      return composeVision(this.composite, s.camera.active && !screenOnly ? this.cameraVideo : null,
        s.screen.active ? this.screenVideo : null, live, constrained)
    } catch {
      return
    }
  }

  confirmPicture(source: VisionSource, bytes: number) {
    const s = usePerceptionStore.getState()
    if (s.pausedAll) return
    const lastSentAt = formatTime()
    const size = Math.round(bytes * .75)
    if (source !== 'screen' && s.camera.active) s.patchCamera({lastSentAt,
      framesSent:s.camera.framesSent+1, bytesSent:s.camera.bytesSent+size})
    if (source !== 'camera' && s.screen.active) s.patchScreen({lastSentAt,
      framesSent:s.screen.framesSent+1, bytesSent:s.screen.bytesSent+size})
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
    for (let pos = 0; pos < pcm.length;) {
      const count = Math.min(320 - this.filled % 320, pcm.length - pos)
      this.samples.set(pcm.subarray(pos, pos+count), this.filled)
      this.filled += count
      pos += count
      if (this.filled % 320) continue
      const frame = this.samples.subarray(this.filled - 320, this.filled)
      this.boundary.observe(frame)
      this.voiced ||= this.boundary.speaking
      if (this.boundary.speaking) {
        this.reply.cancel()
        idle.activity(Date.now(), true)
      }
      const profile = useAppStore.getState().profile
      if (this.captureGeneration !== (profile?.generation || '')) {
        this.utterance = new Utterance()
        this.captureGeneration = profile?.generation || ''
      }
      if (profile?.call_memory || profile?.learning) this.utterance.observe(frame, this.boundary.speaking)
      const release = this.utterance.full || this.boundary.endOfPhrase(this.filled)
      const phrase = release ? this.utterance.take(publicN1x) : ''
      if (this.filled < 16000 && !release && !this.extra) continue
      this.samples.fill(0, this.filled)
      this.filled = 0
      // While speaking, only send actual speech/turn boundaries through the
      // microphone path. Quiet continuations are paced by drain() above.
      if (this.playback.active && !this.voiced && !release && !this.extra) continue
      const silent = this.compressed && !this.voiced && this.samples.every(x=>Math.abs(x)<40)
      const audio = silent ? {silence:true} : {[this.compressed ? 'adpcm' : 'pcm']:
        btoa(String.fromCharCode(...(this.compressed ? encodeIma(this.samples) : new Uint8Array(this.samples.buffer))))}
      // The worker's user_speaking flag holds its listen branch open.
      // Keep it listening on idle video so a greeting cannot swallow the first question.
      if (this.voiced || release || this.extra) this.waitingForInput = false
      const payload = {op:'push', ...audio, user_speaking:!this.extra && (this.waitingForInput || this.boundary.speaking)}
      if (!this.ws) return
      this.enqueue(this.ws, payload, this.extra, phrase, this.voiced, release)
      this.voiced = false
      this.extra = this.screenshotUrl = ''
    }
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

    if (store.camera.active && this.cameraVideo) {
      const frame = this.grabJpeg(this.cameraVideo, 'camera', 640, 0.65)
      if (frame) {
        store.patchCamera({ previewUrl:frame.dataUrl })
      }
    }

    if (store.screen.active && this.screenVideo) {
      const frame = this.grabJpeg(this.screenVideo, 'screen', 1280, 0.6)
      if (frame) {
        store.patchScreen({ previewUrl:frame.dataUrl })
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
      this.cameraVideo.onloadeddata = () => this.captureFrameTick()
      this.lastImageAt = -Infinity
      stream.getVideoTracks()[0]?.addEventListener('ended', () => this.disableCamera())

      store.patchCamera({ permission: 'granted', active: true, lastError: null, framesSent:0, bytesSent:0, lastSentAt:null })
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
    this.lastImageAt = -Infinity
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
      this.screenVideo.onloadeddata = () => this.captureFrameTick()
      this.lastImageAt = -Infinity
      stream.getVideoTracks()[0]?.addEventListener('ended', () => this.disableScreen())

      store.patchScreen({ permission: 'granted', active: true, lastError: null, framesSent:0, bytesSent:0, lastSentAt:null })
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
    this.lastImageAt = -Infinity
    this.screenVideo = null
    usePerceptionStore.getState().patchScreen({ active: false, previewUrl: null })
    this.stopTickerIfIdle()
    this.maybeCloseWs()
  }

  async enableMic(): Promise<boolean> {
    const store = usePerceptionStore.getState()
    if (store.mic.active || this.micStream) return true
    if (!useAppStore.getState().profile) {
      await useAppStore.getState().hydrateBootstrap()
      if (!useAppStore.getState().profile) {
        useAppStore.getState().pushToast({message:'角色尚未同步，请检查工作台连接',variant:'warn'})
        return false
      }
    }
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

        this.feed(pcm16)

        const now = performance.now()
        if (now - lastUiEmit > 90) {
          lastUiEmit = now
          s.patchMic({level:rms})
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

  clearAudioBuffer() {
    this.reply.cancel()
    this.uplink.discardWaiting()
    this.voiced = false
    this.extra = this.screenshotUrl = ''
    this.lastImageAt = -Infinity
    this.utterance = new Utterance()
    this.boundary = new SpeechBoundary()
    this.filled = 0
    this.connectingAudio = []
  }

  disableMic() {
    if (this.ws && usePerceptionStore.getState().wsConnected && !usePerceptionStore.getState().pausedAll) {
      const tail = this.utterance.take(publicN1x)
      if (tail.length >= (publicN1x ? 2150 : 8600)) void this.enrich(this.ws, 'voice', tail)
    }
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
    window.clearInterval(this.pump)
    this.reply.cancel()
    this.uplink = new LiveUplink()
    this.waitingForInput = true
    this.lastImageAt = -Infinity
    this.voiced = false
    this.sentProfile = ''
    this.warned = false
    this.utterance = new Utterance()
    this.boundary = new SpeechBoundary()
    this.connectingAudio = []
    this.compressed = false
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({op:'cancel'}))
    socket?.close()
    this.filled = this.styleRevision = 0
    this.playback = new SpeechPlayout()
    this.awaitingProfiles = []
    this.lastConfirmed = -1
    if (socket) useSessionStore.setState({lastInference:''})
    this.spokenId = this.extra = this.screenshotUrl = ''
    s.setWsConnected(false)
    if (socket) usePetStore.getState().setState('idle')
  }
}

export const perceptionManager = new PerceptionManager()
