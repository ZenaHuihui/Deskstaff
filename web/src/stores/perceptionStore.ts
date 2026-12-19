import { create } from 'zustand'
import type { OsPermissionChannel, OsPermissionEntry } from '../types'
import { api } from '../lib/api'

export type PermissionState = 'idle' | 'requesting' | 'granted' | 'denied' | 'error'
export type PerceptionSourceMode = 'backend' | 'browser'

export interface ChannelStatus {
  permission: PermissionState
  active: boolean
  framesSent: number
  lastSentAt: string | null
  lastError: string | null
  bytesSent: number
  previewUrl: string | null
}

const defaultBackendPerms = (): Record<OsPermissionChannel, OsPermissionEntry> => ({
  screen: { channel: 'screen', status: 'unknown', enabled: false, active: false },
  camera: { channel: 'camera', status: 'unknown', enabled: false, active: false },
  mic: { channel: 'mic', status: 'unknown', enabled: false, active: false },
  accessibility: { channel: 'accessibility', status: 'unknown', enabled: false, active: false },
})

interface PerceptionStoreState {
  sourceMode: PerceptionSourceMode
  backendConnected: boolean
  backendPlatform: string | null
  backendLoading: boolean
  backendPermissions: Record<OsPermissionChannel, OsPermissionEntry>

  wsUrl: string
  wsConnected: boolean
  camera: ChannelStatus
  screen: ChannelStatus
  mic: ChannelStatus & { level: number; chunksSent: number }
  intervalMs: number
  pausedAll: boolean

  setSourceMode: (mode: PerceptionSourceMode) => void
  refreshBackendPermissions: () => Promise<boolean>
  toggleBackendPermission: (channel: OsPermissionChannel, enabled: boolean) => Promise<boolean>
  openBackendSettings: (channel: OsPermissionChannel) => Promise<boolean>

  setWsUrl: (url: string) => void
  setWsConnected: (v: boolean) => void
  setIntervalMs: (ms: number) => void
  setPausedAll: (paused: boolean) => void

  patchCamera: (p: Partial<ChannelStatus>) => void
  patchScreen: (p: Partial<ChannelStatus>) => void
  patchMic: (p: Partial<ChannelStatus & { level: number; chunksSent: number }>) => void
  resetStats: () => void
}

const defaultChannel = (): ChannelStatus => ({
  permission: 'idle',
  active: false,
  framesSent: 0,
  lastSentAt: null,
  lastError: null,
  bytesSent: 0,
  previewUrl: null,
})

const defaultWsUrl = () => {
  if (typeof window === 'undefined') return 'ws://127.0.0.1:8000/ws/perception'
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${protocol}://${window.location.host}${import.meta.env.BASE_URL}ws/perception`
}

export const usePerceptionStore = create<PerceptionStoreState>((set) => ({
  sourceMode: 'browser',
  backendConnected: false,
  backendPlatform: null,
  backendLoading: false,
  backendPermissions: defaultBackendPerms(),

  wsUrl: defaultWsUrl(),
  wsConnected: false,
  camera: defaultChannel(),
  screen: defaultChannel(),
  mic: { ...defaultChannel(), level: 0, chunksSent: 0 },
  intervalMs: 1000,
  pausedAll: false,

  setSourceMode: (sourceMode) => set({ sourceMode }),

  refreshBackendPermissions: async () => {
    set({ backendLoading: true })
    const res = await api.getPermissions()
    if (res?.ok && res.permissions) {
      set({
        backendConnected: true,
        backendPlatform: res.platform,
        backendPermissions: res.permissions,
        backendLoading: false,
      })
      return true
    }
    set({ backendConnected: false, backendLoading: false })
    return false
  },

  toggleBackendPermission: async (channel, enabled) => {
    set({ backendLoading: true })
    const res = await api.setPermission(channel, enabled)
    if (res?.ok && res.permissions) {
      set({
        backendConnected: true,
        backendPlatform: res.platform,
        backendPermissions: res.permissions,
        backendLoading: false,
      })
      return true
    }
    set({ backendConnected: false, backendLoading: false })
    return false
  },

  openBackendSettings: async (channel) => {
    return api.openPermissionSettings(channel)
  },

  setWsUrl: (wsUrl) => set({ wsUrl }),
  setWsConnected: (wsConnected) => set({ wsConnected }),
  setIntervalMs: (intervalMs) => set({ intervalMs }),
  setPausedAll: (pausedAll) => set({ pausedAll }),

  patchCamera: (p) => set((s) => ({ camera: { ...s.camera, ...p } })),
  patchScreen: (p) => set((s) => ({ screen: { ...s.screen, ...p } })),
  patchMic: (p) => set((s) => ({ mic: { ...s.mic, ...p } })),

  resetStats: () =>
    set((s) => ({
      camera: { ...s.camera, framesSent: 0, bytesSent: 0 },
      screen: { ...s.screen, framesSent: 0, bytesSent: 0 },
      mic: { ...s.mic, framesSent: 0, bytesSent: 0, chunksSent: 0 },
    })),
}))
