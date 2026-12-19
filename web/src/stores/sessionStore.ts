import { create } from 'zustand'
import type { ChatMessage, Persona, SourceKind, ToolStep } from '../types'
import { formatTime, uid } from '../lib/utils'
import { usePetStore } from './petStore'
import { useAppStore } from './appStore'
import { useMemoryStore } from './memoryStore'
import { textFollowUp, wantsScreen } from '../lib/liveVision'
import { streamChat } from '../lib/stream'
import { useTasksStore } from './tasksStore'
import { perceptionManager } from '../lib/perception'
import { usePerceptionStore } from './perceptionStore'
import { api } from '../lib/api'
import { soundFX } from '../lib/sound'

interface SessionStoreState {
  messages: ChatMessage[]
  streaming: boolean
  streamingMsgId: string | null
  interrupted: boolean
  where: 'local' | 'cloud'
  lastInference: string
  lastTtftMs: number
  lastTotalMs: number

  hydrate: (persona: Persona) => Promise<void>
  seedOpeningMessages: (persona: Persona) => void
  sendUserMessage: (text: string, opts?: { forceTool?: boolean; withCloud?: boolean; source?: SourceKind }) => void
  interruptStream: () => void
  appendMessage: (msg: Omit<ChatMessage, 'id' | 'timestamp'>) => string
  appendDelta: (id: string, delta: string) => void
  finishStream: (id: string, usage?: { ttft_ms: number; total_ms: number; where: 'local' | 'cloud' }) => void
}

let current: AbortController | null = null

export const useSessionStore = create<SessionStoreState>((set, get) => ({
  messages: [],
  streaming: false,
  streamingMsgId: null,
  interrupted: false,
  where: 'local',
  lastInference: '',
  lastTtftMs: 0,
  lastTotalMs: 0,

  hydrate: async (persona) => {
    const before = get().messages
    const remote = await api.getLatestSession()
    if (get().streaming || get().messages !== before || useAppStore.getState().hiredPersona?.id !== persona.id) return
    if (!remote) return
    if (remote.messages && remote.messages.length > 0) {
      set({ messages: remote.messages })
      return
    }
    get().seedOpeningMessages(persona)
  },

  seedOpeningMessages: (persona) => {
    set({messages: [{id:uid('sys'),role:'system',timestamp:formatTime(),
      content: persona.name + ' 已就绪 · MiniCPM-o 4.5'}]})
  },

  appendMessage: (msg) => {
    const id = uid('msg')
    set((s) => ({
      messages: [...s.messages, { id, timestamp: formatTime(), ...msg }],
    }))
    return id
  },

  appendDelta: (id, delta) => {
    set((s) => {
      const exists = s.messages.some((m) => m.id === id)
      if (!exists) {
        // Real backend streaming started with a server-assigned message id
        return {
          streaming: true,
          streamingMsgId: id,
          messages: [
            ...s.messages,
            {
              id,
              role: 'assistant',
              content: delta,
              timestamp: formatTime(),
              source: s.where === 'cloud' ? 'cloud' : 'local',
              where: s.where,
            },
          ],
        }
      }
      return {
        streamingMsgId: id,
        messages: s.messages.map((m) =>
          m.id === id ? { ...m, content: m.content + delta } : m,
        ),
      }
    })
  },

  finishStream: (id, usage) => {
    set((s) => ({
      streaming: false,
      streamingMsgId: null,
      where: usage?.where ?? s.where,
      lastTtftMs: usage?.ttft_ms ?? s.lastTtftMs,
      lastTotalMs: usage?.total_ms ?? s.lastTotalMs,
      messages: s.messages.map((m) =>
        m.id === id
          ? {
              ...m,
              latencyMs: usage?.total_ms ?? m.latencyMs,
              where: usage?.where ?? m.where,
            }
          : m,
      ),
    }))
    usePetStore.getState().setState('idle')
  },

  // ≤ 120ms instant interrupt per design doc §2.4 / §5
  interruptStream: () => {
    if (!get().streaming && !usePerceptionStore.getState().mic.active && usePetStore.getState().state !== 'speaking' && usePetStore.getState().state !== 'thinking') {
      return
    }
    if (get().streaming && get().messages.some(m => m.id === get().streamingMsgId && m.content))
      void useAppStore.getState().behavior('interrupt')
    current?.abort()
    current = null
    if (usePerceptionStore.getState().mic.active) perceptionManager.disableMic()
    soundFX.playInterrupt()

    const sid = get().streamingMsgId
    set((s) => ({
      streaming: false,
      streamingMsgId: null,
      interrupted: true,
      messages: sid
        ? s.messages.map((m) => (m.id === sid ? { ...m, interrupted: true } : m))
        : s.messages,
    }))
    usePetStore.getState().interruptToListening()
  },

  sendUserMessage: async (rawText, opts) => {
    const text = rawText.trim()
    const app = useAppStore.getState()
    const pet = usePetStore.getState()
    if (!text || !app.hiredPersona) return
    if (!app.profile) {
      await app.hydrateBootstrap()
      const latest = useAppStore.getState()
      if (!latest.profile || latest.hiredPersona?.id !== app.hiredPersona.id) {
        app.pushToast({message:'工作台角色未同步，请刷新后重试',variant:'warn'})
        return
      }
      return get().sendUserMessage(text,opts)
    }
    const capture = usePerceptionStore.getState()
    const screenOnly = !opts?.forceTool && (opts?.source === 'screen' || wantsScreen(text))
    if (screenOnly && (capture.pausedAll || !capture.screen.active)) {
      app.pushToast({message:'没有收到屏幕画面，请点「截图提问」选择要共享的窗口',variant:'warn'})
      return
    }
    if (capture.mic.active) {
      if (opts?.forceTool || !perceptionManager.supplement(text, screenOnly)) {
        app.pushToast({message:'请先结束语音或等待通话连接',variant:'warn'})
        return
      }
      get().appendMessage({role:'user', content:text})
      return
    }
    if (get().streaming) {
      app.pushToast({message:'请等待当前回复完成',variant:'warn'})
      return
    }
    const textOnly = opts?.forceTool || (!screenOnly && textFollowUp(text))
    const picture = textOnly ? undefined : perceptionManager.picture(false,false,screenOnly)
    const image = picture?.url
    if (!image && !textOnly && !capture.pausedAll && (capture.camera.active || capture.screen.active)) {
      app.pushToast({message:'画面尚未就绪，请等预览出现后重试',variant:'warn'})
      return
    }
    const controller = new AbortController()
    current = controller
    get().appendMessage({role:'user', content:text, source:picture?.source})
    const id = get().appendMessage({role:'assistant',content:'',source:picture?.source || 'local',where:'local'})
    set({streaming:true,streamingMsgId:id,interrupted:false,lastInference:''})
    pet.setState('thinking')
    let first = 0
    const started = performance.now()
    try {
      const result = await streamChat(text, app.hiredPersona.traits, controller.signal, chunk => {
        if (current !== controller) return
        if (!first) {
          first = performance.now()
          pet.setState('speaking')
        }
        get().appendDelta(id, chunk)
      }, opts?.forceTool, image, app.profile?.generation, picture?.source)
      if (current !== controller) return
      if (picture && result.inference) perceptionManager.confirmPicture(picture.source,picture.url.length)
      if (result.profile && result.profile.generation === useAppStore.getState().profile?.generation)
        app.acceptProfile(result.profile)
      const info = result.inference
      const hits = result.memories?.length || 0
      set(s => ({
        lastInference: info ? '记忆命中 ' + hits + ' 条 · 第 ' + (info.steering?.layer ?? '—') +
          ' 层注入 ' + info.injection_steps + ' 次' : '',
        messages:s.messages.map(m=>m.id === id ? {...m,content:result.reply,source:hits?'memory':m.source} : m)
      }))
      get().finishStream(id,{ttft_ms:Math.round((first || performance.now()) - started),
        total_ms:Math.round(performance.now()-started),where:'local'})
      if (info?.finish_reason === 'length') app.pushToast({message:'已达到本轮长度上限，发送“继续”可接着回答', variant:'warn'})
      if (result.memory_warning) app.pushToast({message:result.memory_warning, variant:'warn'})
      pet.showBubble({text:result.reply.slice(0,64),source:hits?'memory':'local'})
      if (result.task) {
        useTasksStore.getState().hydrate()
        const failed = result.task.state === 'FAILED'
        app.pushToast({message: failed ? '立项失败，原因见任务看板' :
          result.task.state === 'AWAITING_APPROVAL' ? '请在任务看板审批外派' : '已立项，请在任务看板查看进度',
          variant:failed ? 'warn' : 'success'})
      } else if (result.remembered) {
        void useMemoryStore.getState().hydrate()
        const messages = {created:'已写入长期记忆',exists:'记录已存在，可在记忆页核对',skipped:'本次未写入长期记忆'}
        app.pushToast({message:messages[result.remembered]})
      }
    } catch (err) {
      if (current !== controller || controller.signal.aborted) return
      const reason = err instanceof Error ? err.message : '模型不可用'
      set(s=>({streaming:false,streamingMsgId:null,messages:s.messages.map(m=>m.id === id ?
        {...m,role:'system' as const,content:'发送失败 · ' + reason} : m)}))
      pet.setState('idle')
      app.pushToast({message:reason, variant:'warn'})
    } finally {
      if (current === controller) current = null
    }
  },
}))
