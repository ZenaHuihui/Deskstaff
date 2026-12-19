import type {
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

/**
 * Deskstaff REST API adapter — Aligned with docs/frontend-design.md §7.2
 * Automatically falls back cleanly when backend is not yet connected.
 */
const API_BASE = ''

async function request<T>(path: string, init?: RequestInit, timeoutMs = 1800): Promise<T | null> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const resp = await fetch(`${API_BASE}${path}`, {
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
  async getHealth(): Promise<HealthInfo> {
    const data = await request<Partial<HealthInfo>>('/api/health', { method: 'GET' }, 1200)
    if (data && data.ok) {
      return {
        ok: true,
        mode: 'live',
        model: data.model || 'MiniCPM-o 12B',
        engine: data.engine || 'llama.cpp (INT4)',
        vramUsedGb: data.vramUsedGb ?? 7.8,
        vramTotalGb: data.vramTotalGb ?? 16,
        ttftMs: data.ttftMs ?? 380,
        e2eMs: data.e2eMs ?? 1120,
        wsConnected: true,
        petConnected: data.petConnected ?? true,
      }
    }
    return {
      ok: true,
      mode: 'mock',
      model: 'MiniCPM-o 12B',
      engine: '本地模拟 · 待接后端',
      vramUsedGb: 7.4,
      vramTotalGb: 16,
      ttftMs: 420,
      e2eMs: 1180,
      wsConnected: false,
      petConnected: true,
    }
  },

  async getPersonas(): Promise<Persona[]> {
    const data = await request<{ items?: Persona[] }>('/api/personas')
    return data?.items?.length ? data.items : PERSONA_RESUMES
  },

  /**
   * 关键初始化接口：录用时把选中候选人的人格特征向量、风格设定与招聘需求一并传给后端。
   * 后端可据此初始化 Persona Vector / Soft Prefix 并唤醒本地桌面挂件进程。
   */
  async hirePersona(
    persona: Persona,
    brief: HiringBrief,
    prefs?: FirstRunPrefs,
  ): Promise<{ ok: boolean; mode: 'live' | 'mock'; staff_id: string }> {
    const payload = {
      staff_id: persona.id,
      name: persona.name,
      english_name: persona.englishName,
      mbti: persona.mbti,
      category: persona.category,
      personality_type: persona.personalityType,
      traits_vector: persona.traits,
      work_style: persona.workStyle,
      specialties: persona.specialties,
      quirk: persona.quirk,
      tone_presets: persona.tones,
      hiring_brief: brief,
      preferences: prefs || null,
      launch_pet: true,
    }
    const res = await request<{ ok?: boolean; staff_id?: string }>(
      `/api/personas/${encodeURIComponent(persona.id)}/hire`,
      { method: 'POST', body: JSON.stringify(payload) },
      2400,
    )
    if (res?.ok) {
      return { ok: true, mode: 'live', staff_id: res.staff_id || persona.id }
    }
    return { ok: true, mode: 'mock', staff_id: persona.id }
  },

  async rejectPersona(personaId: string): Promise<{ ok: boolean }> {
    await request(`/api/personas/${encodeURIComponent(personaId)}/reject`, { method: 'POST' })
    return { ok: true }
  },

  async updatePersonaTraits(
    personaId: string,
    traits: Persona['traits'],
  ): Promise<boolean> {
    const res = await request<{ ok?: boolean }>(
      `/api/personas/${encodeURIComponent(personaId)}/traits`,
      { method: 'PATCH', body: JSON.stringify({ traits_vector: traits }) },
    )
    return !!res?.ok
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
  ): Promise<{ reached: boolean; ok: boolean; reason?: string }> {
    try {
      const resp = await fetch(`/api/tasks/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      })
      if (resp.status === 404 || resp.status >= 500) {
        return { reached: false, ok: false }
      }
      const data = (await resp.json().catch(() => ({}))) as { ok?: boolean; reason?: string; error?: string }
      return {
        reached: true,
        ok: resp.ok && data.ok !== false,
        reason: data.reason || data.error,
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
  async getBootstrapState(): Promise<{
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

  async captureScreenshotAsk(prompt?: string): Promise<{ ok: boolean; windowTitle?: string } | null> {
    return request('/api/perception/capture', {
      method: 'POST',
      body: JSON.stringify({ prompt: prompt || '分析当前屏幕内容' }),
    })
  },

  /** 系统 OS 权限控制台 API（对接 desktop/os_permissions.py 或后端集成服务） */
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

  /** 面试问答（优先走真实后端，失败则优雅回落候选人预设回答） */
  async sendInterviewMessage(
    persona: Persona,
    question: string,
    presetKey?: keyof Persona['interviewAnswers'],
  ): Promise<string> {
    const res = await request<{ ok?: boolean; reply?: string }>(
      '/api/chat',
      {
        method: 'POST',
        body: JSON.stringify({
          mode: 'interview',
          persona_id: persona.id,
          traits_vector: persona.traits,
          message: question,
        }),
      },
      4000,
    )
    if (res?.ok && res.reply) return res.reply

    await new Promise((r) => setTimeout(r, 260 + Math.random() * 180))
    if (presetKey && persona.interviewAnswers[presetKey]) {
      return persona.interviewAnswers[presetKey]
    }
    if (/拖延|起不来|懒/.test(question)) return persona.interviewAnswers.procrastinate
    if (/开会|代码|子任务|豆包|多线程|忙/.test(question)) return persona.interviewAnswers.multitask
    if (/缺点|短板|问题/.test(question)) return persona.interviewAnswers.weakness
    if (/嬉皮笑脸|严肃|正经|收敛/.test(question)) return persona.interviewAnswers.seriousCheck
    return persona.interviewAnswers.fallback
  },
}
