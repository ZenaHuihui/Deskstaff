import { create } from 'zustand'
import type { MemoryItem, MemoryLayer } from '../types'
import { INITIAL_MEMORIES } from '../data/mockData'
import { formatTime, uid } from '../lib/utils'
import { api } from '../lib/api'

interface MemoryStoreState {
  items: MemoryItem[]
  query: string
  addedToday: number
  lastDeleted: MemoryItem | null

  hydrate: () => Promise<void>
  searchRemote: (q: string) => Promise<void>
  setQuery: (q: string) => void
  addMemory: (layer: MemoryLayer, content: string, source?: string) => void
  updateMemory: (id: string, content: string) => void
  toggleMuted: (id: string) => void
  deleteWithUndo: (id: string) => MemoryItem | null
  undoDelete: () => void
  clearTempMemories: () => void
}

export const useMemoryStore = create<MemoryStoreState>((set, get) => ({
  items: INITIAL_MEMORIES,
  query: '',
  addedToday: 12,
  lastDeleted: null,

  hydrate: async () => {
    const remote = await api.getMemory()
    if (remote && remote.length > 0) {
      set({ items: remote })
    }
  },

  searchRemote: async (q) => {
    const trimmed = q.trim()
    const remote = await api.getMemory(undefined, trimmed || undefined)
    if (remote && remote.length > 0) {
      set({ items: remote })
    }
  },

  setQuery: (query) => set({ query }),

  addMemory: (layer, content, source = '对话 · 本地写入') => {
    const trimmed = content.trim()
    if (!trimmed) return
    const item: MemoryItem = {
      id: uid('mem'),
      layer,
      content: trimmed,
      source,
      confidence: 0.92,
      lastHit: '刚刚',
      updatedAt: `今天 ${formatTime()}`,
    }
    set((s) => ({ items: [item, ...s.items], addedToday: s.addedToday + 1 }))
    api.createMemory({ layer, content: trimmed, source }).then((saved) => {
      if (saved?.id) {
        set((s) => ({
          items: s.items.map((m) => (m.id === item.id ? { ...m, ...saved } : m)),
        }))
      }
    }).catch(() => {})
  },

  updateMemory: (id, content) => {
    const trimmed = content.trim()
    set((s) => ({
      items: s.items.map((m) =>
        m.id === id ? { ...m, content: trimmed, updatedAt: `今天 ${formatTime()}` } : m,
      ),
    }))
    api.updateMemory(id, { content: trimmed }).catch(() => {})
  },

  toggleMuted: (id) => {
    const current = get().items.find((m) => m.id === id)
    const nextMuted = !current?.muted
    set((s) => ({
      items: s.items.map((m) => (m.id === id ? { ...m, muted: nextMuted } : m)),
    }))
    api.updateMemory(id, { muted: nextMuted }).catch(() => {})
  },

  deleteWithUndo: (id) => {
    const target = get().items.find((m) => m.id === id) || null
    if (!target) return null
    set((s) => ({
      items: s.items.filter((m) => m.id !== id),
      lastDeleted: target,
    }))
    // Fire and forget REST call (5s undo handled client-side before final commit in real backend)
    window.setTimeout(() => {
      if (get().lastDeleted?.id === target.id) {
        api.deleteMemory(target.id).catch(() => {})
        set({ lastDeleted: null })
      }
    }, 5200)
    return target
  },

  undoDelete: () => {
    const item = get().lastDeleted
    if (!item) return
    set((s) => ({
      items: [item, ...s.items],
      lastDeleted: null,
    }))
  },

  clearTempMemories: () => {
    // Called when rejecting a candidate in interview
  },
}))
