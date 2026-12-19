import { create } from 'zustand'
import type {
  BuiltinSkin,
  FirstRunPrefs,
  HealthInfo,
  HiringBrief,
  NavRoute,
  OnboardingStage,
  Persona,
  ToastItem,
} from '../types'
import { uid } from '../lib/utils'
import { api } from '../lib/api'
import { getPersonaById } from '../data/resumes'

interface AppState {
  stage: OnboardingStage
  brief: HiringBrief
  hiredPersona: Persona | null
  rejectedIds: string[]
  toneMode: 'default' | 'serious' | 'relaxed'
  prefs: FirstRunPrefs
  route: NavRoute
  skin: BuiltinSkin
  dnd: boolean
  soundEnabled: boolean
  commandOpen: boolean
  timelineOpen: boolean
  dashboardVisible: boolean
  health: HealthInfo
  toasts: ToastItem[]
  savedMinutesToday: number

  setStage: (stage: OnboardingStage) => void
  setBrief: (brief: Partial<HiringBrief>) => void
  setRoute: (route: NavRoute) => void
  setSkin: (skin: BuiltinSkin) => void
  updatePrefs: (patch: Partial<FirstRunPrefs>) => void
  toggleDnd: () => void
  setSoundEnabled: (v: boolean) => void
  setCommandOpen: (open: boolean) => void
  setTimelineOpen: (open: boolean) => void
  setDashboardVisible: (visible: boolean) => void
  addSavedMinutes: (mins: number) => void
  setToneMode: (mode: 'default' | 'serious' | 'relaxed') => void
  updateHiredTraits: (traits: Persona['traits']) => Promise<boolean>
  markRejected: (id: string) => void
  hirePersona: (persona: Persona) => Promise<void>
  completeFirstRun: (prefs: FirstRunPrefs) => Promise<void>
  switchPersonaDirect: (persona: Persona) => Promise<void>
  resetToOnboarding: () => void
  hydrateBootstrap: () => Promise<void>
  refreshHealth: () => Promise<void>
  refreshMetrics: () => Promise<void>
  pushToast: (t: Omit<ToastItem, 'id'>) => string
  dismissToast: (id: string) => void
}

const loadStoredSkin = (): BuiltinSkin => {
  try {
    const saved = localStorage.getItem('deskstaff_skin') as BuiltinSkin | null
    if (saved && ['obsidian', 'slate', 'graphite', 'emerald'].includes(saved)) {
      document.documentElement.setAttribute('data-skin', saved)
      return saved
    }
  } catch {
    // ignore storage errors
  }
  return 'obsidian'
}

const loadStoredPrefs = (): FirstRunPrefs => {
  try {
    const raw = localStorage.getItem('deskstaff_prefs')
    if (raw) {
      return {
        callName: '你',
        dndStart: '22:30',
        dndEnd: '08:00',
        petEdge: 'right',
        ...JSON.parse(raw),
      }
    }
  } catch {
    // ignore storage errors
  }
  return {
    callName: '你',
    dndStart: '22:30',
    dndEnd: '08:00',
    petEdge: 'right',
  }
}

const STORAGE_STAGE_KEY = 'deskstaff_stage'
const STORAGE_HIRED_KEY = 'deskstaff_hired'

const loadPersistedSession = (): { stage: OnboardingStage; hiredPersona: Persona | null } => {
  try {
    const stage = localStorage.getItem(STORAGE_STAGE_KEY)
    const rawHired = localStorage.getItem(STORAGE_HIRED_KEY)
    if (stage === 'ready' && rawHired) {
      const parsed = JSON.parse(rawHired) as Persona
      if (parsed?.id) {
        return { stage: 'ready', hiredPersona: parsed }
      }
    }
  } catch {
    // ignore storage errors
  }
  return { stage: 'intro', hiredPersona: null }
}

const persistHired = (persona: Persona | null, stage: OnboardingStage) => {
  try {
    localStorage.setItem(STORAGE_STAGE_KEY, stage)
    if (persona) {
      localStorage.setItem(STORAGE_HIRED_KEY, JSON.stringify(persona))
    } else {
      localStorage.removeItem(STORAGE_HIRED_KEY)
    }
  } catch {
    // ignore storage errors
  }
}

const initialPersisted = loadPersistedSession()

export const useAppStore = create<AppState>((set, get) => ({
  stage: initialPersisted.stage,
  brief: {
    title: '个人桌面智能体秘书',
    styles: ['严谨高效', '幽默松弛'],
    needs: ['日程与待办统筹', '深度工作与节奏看护', '文档起草与信息整理'],
  },
  hiredPersona: initialPersisted.hiredPersona,
  rejectedIds: [],
  toneMode: 'default',
  prefs: loadStoredPrefs(),
  route: 'home',
  skin: loadStoredSkin(),
  dnd: false,
  soundEnabled: true,
  commandOpen: false,
  timelineOpen: false,
  dashboardVisible: true,
  savedMinutesToday: 0,
  health: {
    ok: false,
    mode: 'offline',
    model: '检查模型中',
    engine: 'N1X',
    vramUsedGb: 0,
    vramTotalGb: 0,
    ttftMs: 0,
    e2eMs: 0,
    wsConnected: false,
    petConnected: false,
  },
  toasts: [],

  setStage: (stage) => set({ stage }),
  setBrief: (brief) => set((s) => ({ brief: { ...s.brief, ...brief } })),
  setRoute: (route) => set({ route, dashboardVisible: true }),
  setSkin: (skin) => {
    document.documentElement.setAttribute('data-skin', skin)
    try {
      localStorage.setItem('deskstaff_skin', skin)
    } catch {
      // ignore
    }
    set({ skin })
  },
  updatePrefs: (patch) => {
    const next = { ...get().prefs, ...patch }
    try {
      localStorage.setItem('deskstaff_prefs', JSON.stringify(next))
    } catch {
      // ignore
    }
    set({ prefs: next })
    api.patchPreferences(patch).then(ok => {
      if (!ok) get().pushToast({message:'偏好仅已保存到此浏览器',variant:'warn'})
    })
  },
  toggleDnd: () => set((s) => ({ dnd: !s.dnd })),
  setSoundEnabled: (v) => set({ soundEnabled: v }),
  setCommandOpen: (open) => set({ commandOpen: open }),
  setTimelineOpen: (timelineOpen) => set({ timelineOpen }),
  setDashboardVisible: (visible) => set({ dashboardVisible: visible }),
  addSavedMinutes: (mins) => set((s) => ({ savedMinutesToday: s.savedMinutesToday + mins })),
  setToneMode: (mode) => set({ toneMode: mode }),
  updateHiredTraits: async (traits) => {
    const current = get().hiredPersona
    if (!current || !await api.updatePersonaTraits(current.id, traits)) {
      get().pushToast({message: '人格保存失败，请检查后端', variant: 'warn'})
      return false
    }
    const updated: Persona = { ...current, traits }
    persistHired(updated, get().stage)
    set({ hiredPersona: updated })
    return true
  },
  markRejected: (id) =>
    set((s) => ({
      rejectedIds: s.rejectedIds.includes(id) ? s.rejectedIds : [...s.rejectedIds, id],
    })),

  hirePersona: async (persona) => {
    set({ hiredPersona: persona, toneMode: 'default', stage: 'guide' })
  },

  completeFirstRun: async (prefs) => {
    const persona = get().hiredPersona
    if (!persona || !(await api.hirePersona(persona, get().brief, prefs)).ok) {
      get().pushToast({message:'未能保存录用信息，请检查后端',variant:'warn'})
      return
    }
    try {
      localStorage.setItem('deskstaff_prefs', JSON.stringify(prefs))
    } catch {
      // ignore
    }
    persistHired(persona, 'ready')
    set({ prefs, stage: 'ready', route: 'home', dashboardVisible: true })
    get().pushToast({
      message: `已保存人格向量 · 工作台已就绪`,
      variant: 'success',
      durationMs: 3200,
    })
  },

  switchPersonaDirect: async (persona) => {
    if (!(await api.hirePersona(persona, get().brief, get().prefs)).ok) {
      get().pushToast({message:'切换失败，请检查后端',variant:'warn'})
      return
    }
    persistHired(persona, 'ready')
    set({ hiredPersona: persona, toneMode: 'default' })
    get().pushToast({
      message: `已切换为「${persona.name}」（${persona.mbti}）`,
      variant: 'success',
      durationMs: 2600,
    })
  },

  resetToOnboarding: async () => {
    if (!await api.resetState()) {
      get().pushToast({message:'重置失败，请检查后端',variant:'warn'})
      return
    }
    persistHired(null, 'intro')
    set({
      stage: 'intro',
      hiredPersona: null,
      dashboardVisible: true,
      route: 'home',
      toneMode: 'default',
    })
  },

  hydrateBootstrap: async () => {
    const remote = await api.getBootstrapState()
    if (!remote) return
    if (!remote.onboarded || !remote.staff_id) {
      if (get().stage === 'ready') {
        persistHired(null, 'intro')
        set({stage:'intro', hiredPersona:null})
      }
      return
    }
    const base = getPersonaById(remote.staff_id)
    if (!base) return
    const hydrated: Persona = remote.traits_vector
      ? { ...base, traits: remote.traits_vector }
      : base
    persistHired(hydrated, 'ready')
    set((s) => ({
      stage: 'ready',
      hiredPersona: hydrated,
      prefs: remote.preferences ? { ...s.prefs, ...remote.preferences } : s.prefs,
    }))
  },

  refreshHealth: async () => {
    const health = await api.getHealth()
    set({ health })
  },

  refreshMetrics: async () => {
    const metrics = await api.getMetricsToday()
    if (!metrics) return
    if (typeof metrics.saved_minutes_today === 'number') {
      set({ savedMinutesToday: metrics.saved_minutes_today })
    }
  },

  pushToast: (t) => {
    const id = uid('toast')
    const item: ToastItem = { id, durationMs: 3000, variant: 'info', ...t }
    set((s) => ({ toasts: [...s.toasts.slice(-3), item] }))
    const ms = item.durationMs ?? 3000
    window.setTimeout(() => {
      get().dismissToast(id)
    }, ms)
    return id
  },

  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}))
