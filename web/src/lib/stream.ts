import type { VisionSource } from './liveUplink'
import type { AdaptiveProfile, PersonaTraitsVector } from '../types'

export function toPersonality(t: PersonaTraitsVector) {
  return {
    openness: t.openness / 100,
    conscientiousness: t.conscientiousness / 100,
    extraversion: t.extraversion / 100,
    agreeableness: t.agreeableness / 100,
    emotional_stability: t.emotionalStability / 100,
  }
}

export function matchesProfile(signature: string, actual: unknown) {
  if (!signature || typeof actual !== 'object' || !actual) return false
  const expected: Record<string, number> = JSON.parse(signature)
  return Object.keys(expected).length === 5 && Object.keys(actual).length === 5 &&
    Object.entries(expected).every(([key, value]) => (actual as Record<string, unknown>)[key] === value)
}

interface Completion {
  event: 'done'
  profile?: AdaptiveProfile
  reply: string
  memories?: {id: number; content: string}[]
  remembered?: 'created'|'exists'|'skipped'
  memory_warning?: string
  inference?: {finish_reason?: string; injection_steps: number; steering?: {layer: number}; first_text_ms: number}
  task?: {id: string; state: string}
}

export async function streamChat(
  message: string, traits: PersonaTraitsVector, signal: AbortSignal,
  delta: (text: string) => void, task = false, image?: string, generation?: string, imageSource?: VisionSource,
): Promise<Completion> {
  const response = await fetch((import.meta.env?.BASE_URL || '/') + 'api/chief/chat/stream', {
    method: 'POST', headers: {'Content-Type':'application/json'}, signal,
    body: JSON.stringify({message, interaction:generation ? {generation, event_id:crypto.randomUUID()} : undefined,
      personality: toPersonality(traits), force_channel: task ? 'task' : 'chat', image, image_source:imageSource}),
  })
  if (!response.ok || !response.body) {
    const err = await response.json().catch(() => null)
    throw new Error(err?.error?.message || '推理请求失败 HTTP ' + response.status)
  }
  const reader = response.body.getReader()
  const decode = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const {value, done} = await reader.read()
      if (done) throw new Error('模型连接提前结束，本轮未完成')
      buffer += decode.decode(value, {stream: true})
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''
      for (const line of lines) {
        if (!line.startsWith('data:')) continue
        const event = JSON.parse(line.slice(5))
        if (event.event === 'error') throw new Error(event.message || '推理中断')
        if (event.event === 'delta') delta(event.text)
        if (event.event === 'done') return event as Completion
      }
    }
  } finally { reader.releaseLock() }
}
