import { create } from 'zustand'
import type { ChatMessage, Persona, SourceKind, ToolStep } from '../types'
import { formatTime, uid } from '../lib/utils'
import { usePetStore } from './petStore'
import { useAppStore } from './appStore'
import { usePrivacyStore } from './privacyStore'
import { useMemoryStore } from './memoryStore'
import { wsClient } from '../lib/ws'
import { api } from '../lib/api'
import { soundFX } from '../lib/sound'

interface SessionStoreState {
  messages: ChatMessage[]
  streaming: boolean
  streamingMsgId: string | null
  interrupted: boolean
  where: 'local' | 'cloud'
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

let streamTimers: number[] = []

function clearStreamTimers() {
  streamTimers.forEach((t) => window.clearTimeout(t))
  streamTimers = []
}

export const useSessionStore = create<SessionStoreState>((set, get) => ({
  messages: [],
  streaming: false,
  streamingMsgId: null,
  interrupted: false,
  where: 'local',
  lastTtftMs: 420,
  lastTotalMs: 1180,

  hydrate: async (persona) => {
    const remote = await api.getLatestSession()
    if (remote?.messages && remote.messages.length > 0) {
      set({ messages: remote.messages })
      return
    }
    get().seedOpeningMessages(persona)
  },

  seedOpeningMessages: (persona) => {
    const existing = get().messages
    if (existing.length > 0) return
    set({
      messages: [
        {
          id: uid('sys'),
          role: 'system',
          content: `${persona.name} 已入职 · 人格向量注入本地 MiniCPM-o 12B`,
          timestamp: formatTime(),
        },
        {
          id: uid('mref'),
          role: 'memory-ref',
          content: '已载入 3 条语义习惯、3 条昨日进度与 2 条语气偏好',
          timestamp: formatTime(),
          memoryRef: {
            layer: 'episodic',
            id: 'mem_4',
            content: '《Q4 产品方案》第 6–7 页昨日卡在对比维度选择上',
          },
        },
        {
          id: uid('msg'),
          role: 'assistant',
          content: persona.morningTemplate,
          timestamp: formatTime(),
          source: 'calendar',
          where: 'local',
          latencyMs: 390,
        },
      ],
    })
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
    if (!get().streaming && usePetStore.getState().state !== 'speaking' && usePetStore.getState().state !== 'thinking') {
      return
    }
    clearStreamTimers()
    soundFX.playInterrupt()
    wsClient.send({ type: 'interrupt' })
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

  sendUserMessage: (rawText, opts) => {
    const text = rawText.trim()
    if (!text) return
    clearStreamTimers()

    const app = useAppStore.getState()
    const pet = usePetStore.getState()
    const persona = app.hiredPersona

    get().appendMessage({ role: 'user', content: text })
    pet.setState('thinking')

    // Tone adjustment detection (instant persona delta)
    let toneChangedMsg: string | null = null
    if (/别嬉皮笑脸|严肃|正经|收敛/.test(text)) {
      app.setToneMode('serious')
      toneChangedMsg = '已施加 persona delta：今日收敛语气 · 正式简洁'
    } else if (/放松点|轻松点|活泼点|别这么严肃/.test(text)) {
      app.setToneMode('relaxed')
      toneChangedMsg = '已施加 persona delta：今日放轻松 · 温和自然'
    } else if (/恢复默认/.test(text)) {
      app.setToneMode('default')
      toneChangedMsg = '已恢复默认人格基线'
    }

    if (toneChangedMsg) {
      get().appendMessage({ role: 'system', content: toneChangedMsg })
    }

    // Try live WebSocket first; if offline, run high-fidelity local streaming simulation
    const sentLive = wsClient.send({
      type: 'chat.send',
      text,
      staff_id: persona?.id,
      tone_mode: useAppStore.getState().toneMode,
    })
    if (sentLive) {
      set({ streaming: true, interrupted: false })
      return
    }

    // Detect delegation / cloud redaction workflow
    const isCloudTask =
      opts?.withCloud ||
      /(竞品|长文档|豆包|kimi|deepseek|外派|子任务|整理成对比表|报价)/i.test(text)

    let auditId: string | undefined
    let toolMsgId: string | undefined

    if (isCloudTask || opts?.forceTool) {
      const steps: ToolStep[] = [
        { phase: 'plan', label: 'plan', detail: '拆解为：读取 → 提取 → 对齐维度 → 生成表格', status: 'done', where: 'local', ms: 180 },
        { phase: 'dispatch', label: 'dispatch', detail: '本地解析 3 份文档；维度对齐交由云端 A 复核（已脱敏）', status: 'running', where: isCloudTask ? 'cloud' : 'local' },
        { phase: 'verify', label: 'verify', detail: '交叉核对三份资料维度是否可比', status: 'pending', where: 'local' },
        { phase: 'commit', label: 'commit', detail: '写入项目目录并汇报差异点', status: 'pending', where: 'local' },
      ]
      toolMsgId = get().appendMessage({
        role: 'tool',
        content: '',
        toolSummary: isCloudTask ? '读取 3 个文件 · 脱敏调用云端 A · 2.1s' : '读取 3 个文件 · 0.9s · 本地',
        toolSteps: steps,
        where: isCloudTask ? 'cloud' : 'local',
        source: isCloudTask ? 'cloud' : 'local',
      })
      pet.setState('working', '提取要点')

      if (isCloudTask) {
        const audit = usePrivacyStore.getState().appendAudit({
          task: text.length > 14 ? `${text.slice(0, 14)}…` : text,
          chars: 1246,
          target: '云端 A',
          entitiesCount: 3,
          status: 'masked',
          originalText: `用户请求「${text}」。引用文件：/Users/zenahui/Desktop/Q4产品方案.pptx；涉及客户：明澈科技，预算上限 ¥180,000。`,
          maskedText: `用户请求「${text}」。引用文件：⟨PATH_1⟩；涉及客户：⟨ORG_1⟩，预算上限 ⟨AMOUNT_1⟩。`,
          mappings: [
            { placeholder: '⟨PATH_1⟩', original: '/Users/zenahui/Desktop/Q4产品方案.pptx', kind: 'PATH' },
            { placeholder: '⟨ORG_1⟩', original: '明澈科技', kind: 'ORG' },
            { placeholder: '⟨AMOUNT_1⟩', original: '¥180,000', kind: 'AMOUNT' },
          ],
        })
        auditId = audit.id
      }
    }

    // Compose reply honoring persona + toneMode
    const tone = useAppStore.getState().toneMode
    const prefix = persona?.tones[tone]?.prefix || ''
    let fullReply = ''
    let replySource: SourceKind = opts?.source || (isCloudTask ? 'cloud' : 'local')

    if (toneChangedMsg) {
      fullReply =
        tone === 'serious'
          ? `${prefix}收到。接下来只给结论、风险和下一步动作。现在优先处理哪一项？`
          : tone === 'relaxed'
            ? `${prefix}没问题，今天咱们松弛一点，边推进边聊。`
            : '已切回我的默认风格。有需要随时交代。'
      replySource = 'memory'
    } else if (isCloudTask) {
      fullReply = `${prefix}三份资料已完成本地解析，涉及客户名与预算已通过脱敏网关掩码后发往云端 A 复核。对比维度建议锁定「部署成本 / 端到端延迟 / 隐私边界」，结果已同步写入任务卡片。`
    } else if (/会议|813|日程/.test(text)) {
      fullReply = `${prefix}今天 14:00 有线上评审会，会议号 813 224。材料已在桌面，我会在 13:50 轻声提醒你。`
      replySource = 'calendar'
    } else if (/这个再改|对比表|第\s*7\s*页|ppt/i.test(text)) {
      fullReply = `${prefix}已定位当前窗口：Q4产品方案.pptx 第 7 页对比表。建议删掉冗余描述列，补上「离线可用性」与「TTFT 延迟」两行。要我直接生成替换草稿吗？`
      replySource = 'screen'
    } else if (/咖啡|累|困/.test(text)) {
      fullReply = persona?.coffeeTemplate || '现在 09:35，按你的习惯该喝第一杯美式了。'
      replySource = 'memory'
    } else if (/记住/.test(text)) {
      useMemoryStore.getState().addMemory('semantic', text.replace(/^记住[:：]?\s*/, ''), '对话 · 显式写入')
      fullReply = `${prefix}已写入本地语义记忆库，仅本机 12B 模型可读。`
      replySource = 'memory'
    } else {
      fullReply = `${prefix}收到。结合当前桌面上下文与本地记忆，我已记下「${text}」。要我直接拆解成 3 步任务加入看板吗？`
      replySource = 'local'
    }

    const msgId = get().appendMessage({
      role: 'assistant',
      content: '',
      source: replySource,
      where: isCloudTask ? 'cloud' : 'local',
      auditId,
    })

    set({ streaming: true, streamingMsgId: msgId, interrupted: false, where: isCloudTask ? 'cloud' : 'local' })

    const chars = Array.from(fullReply)
    const startDelay = 360
    const ttft = 340 + Math.floor(Math.random() * 110)

    const tStart = window.setTimeout(() => {
      if (get().streamingMsgId !== msgId) return
      pet.setState('speaking')
      pet.showBubble({
        text: fullReply.length > 36 ? `${fullReply.slice(0, 36)}…` : fullReply,
        source: replySource,
        expandable: fullReply.length > 36,
      })

      if (toolMsgId) {
        set((s) => ({
          messages: s.messages.map((m) =>
            m.id === toolMsgId
              ? {
                  ...m,
                  toolSteps: [
                    { phase: 'plan', label: 'plan', detail: '拆解为：读取 → 提取 → 对齐维度 → 生成表格', status: 'done', where: 'local', ms: 180 },
                    { phase: 'dispatch', label: 'dispatch', detail: '本地解析 3 份文档；维度对齐由云端 A 复核（已脱敏）', status: 'done', where: isCloudTask ? 'cloud' : 'local', ms: 1120 },
                    { phase: 'verify', label: 'verify', detail: '三份资料维度可比性校验通过', status: 'done', where: 'local', ms: 430 },
                    { phase: 'commit', label: 'commit', detail: '结果已写入对比表并更新任务状态', status: 'done', where: 'local', ms: 370 },
                  ],
                }
              : m,
          ),
        }))
      }

      // Stream 2 chars every 32ms (~60 chars/s, comfortable real-time cadence)
      let i = 0
      const step = () => {
        if (get().streamingMsgId !== msgId) return
        if (i >= chars.length) {
          get().finishStream(msgId, {
            ttft_ms: ttft,
            total_ms: ttft + Math.round(chars.length * 14),
            where: isCloudTask ? 'cloud' : 'local',
          })
          return
        }
        const chunk = chars.slice(i, i + 2).join('')
        i += 2
        get().appendDelta(msgId, chunk)
        const nextT = window.setTimeout(step, 30)
        streamTimers.push(nextT)
      }
      step()
    }, startDelay)
    streamTimers.push(tStart)
  },
}))
