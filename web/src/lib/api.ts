import type {
  AdaptiveProfile,
  AuditRecord,
  BackendPermissionsResponse,
  ChatMessage,
  FirstRunPrefs,
  HealthInfo,
  HiringBrief,
  MemoryItem,
  MemoryLayer,
  NetworkPolicy,
  OsPermissionChannel,
  Persona,
  TaskItem,
  TaskStatus,
} from '../types'
import { PERSONA_RESUMES } from '../data/resumes'

const root = import.meta.env.BASE_URL
const API_BASE = root + 'api/chief/dashboard'
async function request<T>(path: string, init?: RequestInit, timeoutMs = 45000): Promise<T | null> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const resp = await fetch(path.startsWith('/api/permissions') ? root + path.slice(1) : API_BASE + path.slice(4), {
      ...init,
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        ...(init?.headers || {}),
      },
    })
    if (!resp.ok) return null
    return (await resp.json()) as T
  } catch {
    return null
  } finally {
    window.clearTimeout(timer)
  }
}

export const api = {
  getInferenceMetrics: () => request<import('../types').InferenceMetrics>('/api/metrics/inference', {cache:'no-store'}, 4300),
  async getHealth(): Promise<HealthInfo> {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 5000)
    const health = await fetch(root + 'api/chief/health', {cache:'no-store', signal:controller.signal})
      .then(r => r.ok ? r.json() : null).catch(() => null).finally(() => window.clearTimeout(timer))
    const live = health?.ok && health.model_provider === 'hackson'
    return {
      ok: !!live, mode: live ? 'live' : 'offline',
      model: live ? 'MiniCPM-o 4.5' : '后端未连接',
      engine: live ? 'N1X · ' + (health.embedding_ready ? 'Qwen3 检索就绪' : '检索不可用') : '正在重连工作台后端',
      vramUsedGb: 0, vramTotalGb: 0, ttftMs: 0, e2eMs: 0,
      wsConnected: false, petConnected: false,
    }
  },

  async getPersonas(): Promise<Persona[]> {
    return PERSONA_RESUMES
  },

  async hirePersona(
    persona: Persona,
    brief: HiringBrief,
    prefs?: FirstRunPrefs,
  ): Promise<{ ok: boolean; mode: 'live' | 'offline'; staff_id: string; profile?: AdaptiveProfile }> {
    const payload = {
      staff_id: persona.id,
      name: persona.name,
      traits_vector: persona.traits,
      hiring_brief: brief,
      preferences: prefs || null,
    }
    const res = await request<{ ok?: boolean; staff_id?: string; profile: AdaptiveProfile }>(
      `/api/personas/${encodeURIComponent(persona.id)}/hire`,
      { method: 'POST', body: JSON.stringify(payload) },
      8000,
    )
    if (res?.ok) {
      return { ok: true, mode: 'live', staff_id: res.staff_id || persona.id, profile: res.profile }
    }
    return { ok: false, mode: 'offline', staff_id: persona.id }
  },

  async rejectPersona(personaId: string): Promise<{ ok: boolean }> {
    const result = await request<{ok:boolean}>(`/api/personas/${encodeURIComponent(personaId)}/reject`, {method:'POST'})
    return {ok: !!result?.ok}
  },

  async updatePersonaTraits(
    personaId: string,
    traits: Persona['traits'],
    generation?: string,
  ): Promise<AdaptiveProfile | null> {
    const res = await request<{ profile: AdaptiveProfile }>(
      `/api/personas/${encodeURIComponent(personaId)}/traits`,
      { method: 'PATCH', body: JSON.stringify({ traits_vector: traits, generation }) },
    )
    return res?.profile ?? null
  },

  async adaptation(generation: string, settings: Partial<Pick<AdaptiveProfile,'learning'|'call_memory'>>) {
    const res = await request<{profile:AdaptiveProfile}>('/api/adaptation', {
      method:'PATCH', body:JSON.stringify({generation, ...settings}),
    })
    return res?.profile
  },

  async proactive(generation: string, ticket?: string) {
    return request<{ticket?:string; reply?:string; inference?:{injection_steps?:number}}>('/api/proactive', {
      method:'POST',body:JSON.stringify({generation,ticket}),
    },20000)
  },

  async interact(generation: string, kind: 'voice'|'supplement'|'complete'|'interrupt', value = '') {
    return request<{
      profile: AdaptiveProfile
      hits?: Array<{id:string; content:string}>
      retrieval?: "qwen" | "local"
      transcript?: string
      saved?: string
      warning?: string
    }>('/api/interaction', {
      method:'POST', body:JSON.stringify({
        generation, kind, event_id:crypto.randomUUID(),
        ...(kind === 'voice' ? {pcm:value, codec:import.meta.env.VITE_PUBLIC_N1X === '1' ? 'ima4' : 'pcm16'} : {text:value}),
      }),
    }, 22000)
  },

  async managedTask(id: string, action?: Record<string, string>) {
    return request<{
      id: string; state: string; result: string; error: string
      steps: {title: string; state: string; inference?: {injection_steps: number}}[]
      approval?: {id: string; agent: string; payload: {query: string}}
      job?: {id: string; question: string}
    }>('/api/managed/' + encodeURIComponent(id), action ? {method:'POST', body: JSON.stringify(action)} : {})
  },

  async getTasks(status?: TaskStatus): Promise<TaskItem[] | null> {
    const q = status ? `?status=${encodeURIComponent(status)}` : ''
    const data = await request<{ items?: TaskItem[] }>(`/api/tasks${q}`)
    return data?.items ?? null
  },

  async createTask(payload: { title: string; status: TaskStatus; step: string }): Promise<TaskItem | null> {
    const data = await request<{ ok?: boolean; item?: TaskItem }>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    return data?.item ?? null
  },

  async patchTask(
    id: string,
    patch: Partial<TaskItem>,
  ): Promise<{ reached: boolean; ok: boolean; reason?: string; profile?: AdaptiveProfile }> {
    try {
      const resp = await fetch(`${API_BASE}/tasks/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      })
      if (resp.status === 404 || resp.status >= 500) {
        return { reached: false, ok: false }
      }
      const data = (await resp.json().catch(() => ({}))) as { ok?: boolean; reason?: string; error?: string; profile?: AdaptiveProfile }
      return {
        reached: true,
        ok: resp.ok && data.ok !== false,
        reason: data.reason || data.error, profile: data.profile,
      }
    } catch {
      return { reached: false, ok: false }
    }
  },

  async getMemory(layer?: MemoryLayer, q?: string): Promise<MemoryItem[] | null> {
    const params = new URLSearchParams()
    if (layer) params.set('layer', layer)
    if (q) params.set('q', q)
    const qs = params.toString() ? `?${params.toString()}` : ''
    const data = await request<{ items?: MemoryItem[] }>(`/api/memory${qs}`)
    return data?.items ?? null
  },

  async createMemory(payload: { layer: MemoryLayer; content: string; source: string }): Promise<MemoryItem | null> {
    const data = await request<{ ok?: boolean; item?: MemoryItem }>('/api/memory', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    return data?.item ?? null
  },

  async updateMemory(id: string, patch: Partial<Pick<MemoryItem, 'content' | 'muted'>>): Promise<boolean> {
    const data = await request<{ ok?: boolean }>(`/api/memory/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    })
    return !!data?.ok
  },

  async deleteMemory(id: string): Promise<boolean> {
    const data = await request<{ ok?: boolean }>(`/api/memory/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    })
    return !!data?.ok
  },

  async getPrivacyAudit(limit = 50): Promise<AuditRecord[] | null> {
    const data = await request<{ items?: AuditRecord[] }>(`/api/privacy/audit?limit=${limit}`)
    return data?.items ?? null
  },

  async getAuditDiff(id: string): Promise<AuditRecord | null> {
    return request<AuditRecord>(`/api/privacy/audit/${encodeURIComponent(id)}/diff`)
  },

  async clearAuditMappings(id: string): Promise<boolean> {
    const data = await request<{ ok?: boolean }>(
      `/api/privacy/audit/${encodeURIComponent(id)}/mappings`,
      { method: 'DELETE' },
    )
    return !!data?.ok
  },

  async getPolicy(): Promise<NetworkPolicy | null> {
    const data = await request<{ network_policy?: NetworkPolicy }>('/api/policy')
    return data?.network_policy ?? null
  },

  async patchPolicy(policy: NetworkPolicy): Promise<boolean> {
    const data = await request<{ ok?: boolean }>('/api/policy', {
      method: 'PATCH',
      body: JSON.stringify({ network_policy: policy }),
    })
    return !!data?.ok
  },

  async getMetricsToday(): Promise<{ memory_added_today?: number; saved_minutes_today?: number } | null> {
    return request('/api/metrics/today')
  },

  /** 获取当前入职状态与已雇佣秘书（供新标签页 / 挂件点击唤起时直达工作台） */
  async getBootstrapState(): Promise<Partial<AdaptiveProfile> & {
    onboarded?: boolean
    staff_id?: string
    traits_vector?: Persona['traits']
    preferences?: Partial<FirstRunPrefs>
  } | null> {
    return request('/api/state')
  },

  async resetState(): Promise<boolean> {
    const data = await request<{ ok?: boolean }>('/api/state/reset', { method: 'POST' })
    return !!data?.ok
  },

  async getLatestSession(): Promise<{ messages?: ChatMessage[] } | null> {
    return request('/api/sessions/latest')
  },

  async patchPreferences(prefs: Partial<FirstRunPrefs>): Promise<boolean> {
    const data = await request<{ ok?: boolean }>('/api/preferences', {
      method: 'PATCH',
      body: JSON.stringify(prefs),
    })
    return !!data?.ok
  },

  async deleteTask(id: string) {
    return !!(await request<{ok:boolean}>('/api/tasks/' + encodeURIComponent(id), {method:'DELETE'}))?.ok
  },

  async consolidate() {
    const result = await fetch(root + 'api/chief/memory/consolidate', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}',
    })
    const data = await result.json()
    if (!result.ok) throw new Error(data.error?.message || '整理记忆失败')
    return data.summary as {create:number; update:number; error:number}
  },

  // Use browser permissions by default. The optional OS bridge is a separate process.
  async getPermissions(): Promise<BackendPermissionsResponse | null> {
    return request<BackendPermissionsResponse>('/api/permissions', { method: 'GET' }, 1500)
  },

  async setPermission(
    channel: OsPermissionChannel,
    enabled: boolean,
  ): Promise<BackendPermissionsResponse | null> {
    return request<BackendPermissionsResponse>(
      `/api/permissions/${encodeURIComponent(channel)}`,
      { method: 'POST', body: JSON.stringify({ enabled }) },
      3000,
    )
  },

  async openPermissionSettings(channel: OsPermissionChannel): Promise<boolean> {
    const res = await request<{ ok?: boolean }>(
      '/api/permissions/open-settings',
      { method: 'POST', body: JSON.stringify({ channel }) },
      2000,
    )
    return !!res?.ok
  },

  async sendInterviewMessage(persona: Persona, question: string, _key?: keyof Persona['interviewAnswers']) {
    const res = await fetch(root + 'api/chief/dashboard/interview', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({staff_id:persona.id, traits_vector: persona.traits, message: question}),
    })
    const data = await res.json()
    if (!res.ok || !data.reply) throw new Error(data.error?.message || '面试服务暂时不可用')
    return String(data.reply)
  },
}
