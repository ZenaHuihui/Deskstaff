import { create } from 'zustand'
import type { MemoryItem, MemoryLayer } from '../types'
import { api } from '../lib/api'
import { useAppStore } from './appStore'

interface MemoryStoreState {
  items: MemoryItem[]
  query: string
  addedToday: number
  hydrate: () => Promise<void>
  searchRemote: (q: string) => Promise<void>
  setQuery: (q: string) => void
  addMemory: (layer: MemoryLayer, content: string, source?: string) => Promise<boolean>
  updateMemory: (id: string, content: string) => Promise<boolean>
  toggleMuted: (id: string) => Promise<void>
  deleteWithUndo: (id: string) => MemoryItem | null
  undoDelete: (id: string) => void
}

const pending = new Map<string, number>()
let generation = 0
function warn(message: string) {
  useAppStore.getState().pushToast({message, variant: 'warn'})
  return false
}

export const useMemoryStore = create<MemoryStoreState>((set, get) => ({
  items: [],
  query: '',
  addedToday: 0,

  hydrate: async () => {
    await Promise.all([
      get().searchRemote(get().query),
      api.getMetricsToday().then(data => {
        if (data?.memory_added_today != null) set({addedToday: data.memory_added_today})
      }),
    ])
  },

  searchRemote: async (q) => {
    const request = ++generation
    const remote = await api.getMemory(undefined, q.trim() || undefined)
    if (request !== generation || get().query !== q) return
    if (remote) set({items: remote.filter(m => !pending.has(m.id))})
    else warn('记忆读取失败，请检查后端与嵌入服务')
  },

  setQuery: (query) => set({ query }),

  addMemory: async (layer, content, source = '手动新增') => {
    if (!await api.createMemory({layer, content:content.trim(), source})) return warn('记忆写入失败')
    set({query: ''})
    await get().hydrate()
    return true
  },

  updateMemory: async (id, content) => {
    if (!await api.updateMemory(id, {content:content.trim()})) return warn('修改失败，请重试')
    await get().hydrate()
    return true
  },

  toggleMuted: async (id) => {
    const item = get().items.find(m => m.id === id)
    if (!item || !await api.updateMemory(id, {muted:!item.muted})) {
      warn('记忆状态更新失败')
      return
    }
    await get().hydrate()
    useAppStore.getState().pushToast({message:item.muted ? '已恢复记忆' : '已暂停检索这条记忆'})
  },

  deleteWithUndo: (id) => {
    const item = get().items.find(m => m.id === id)
    if (!item || pending.has(id)) return null
    set(s => ({items:s.items.filter(m => m.id !== id)}))
    pending.set(id, window.setTimeout(async () => {
      if (!await api.deleteMemory(id)) warn('删除失败，请重试')
      pending.delete(id)
      await get().hydrate()
    }, 5200))
    return item
  },

  undoDelete: (id) => {
    window.clearTimeout(pending.get(id))
    pending.delete(id)
    get().hydrate()
  },
}))
