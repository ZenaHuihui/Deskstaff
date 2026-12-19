import { create } from 'zustand'
import type { TaskItem, TaskStatus } from '../types'
import { useAppStore } from './appStore'
import { api } from '../lib/api'

/**
 * Legal state transitions per docs/frontend-design.md §4.6:
 *   draft -> active
 *   active -> blocked
 *   any -> done
 */
export function isLegalTransition(from: TaskStatus, to: TaskStatus): { ok: boolean; reason?: string } {
  if (from === to) return { ok: true }
  if (to === 'done') return { ok: true }
  if (from === 'draft' && to === 'active') return { ok: true }
  if (from === 'active' && to === 'blocked') return { ok: true }
  if (from === 'blocked' && to === 'active') return { ok: true } // unblock after confirmation
  return {
    ok: false,
    reason: `不允许从「${from}」直接移至「${to}」（合法路径：draft → active → blocked，任意 → done）`,
  }
}

interface TasksStoreState {
  items: TaskItem[]
  hydrate: () => Promise<void>
  addTask: (title: string, status?: TaskStatus, step?: string) => void
  moveTask: (
    id: string,
    to: TaskStatus,
    blockedReason?: string,
  ) => { ok: boolean; reason?: string }
  removeTask: (id: string) => void
}

let revision = 0

export const useTasksStore = create<TasksStoreState>((set, get) => ({
  items: [],

  hydrate: async () => {
    const request = ++revision
    const remote = await api.getTasks()
    if (remote && request === revision) {
      set({ items: remote })
    }
  },

  addTask: async (title, status = 'draft', step = '待拆解执行步骤') => {
    const t = title.trim()
    if (!t) return
    const item = await api.createTask({title:t, status, step})
    if (!item) {
      useAppStore.getState().pushToast({message:'任务写入失败',variant:'warn'})
      return
    }
    await get().hydrate()
    useAppStore.getState().pushToast({message:'已创建任务',variant:'success'})
  },

  moveTask: (id, to, blockedReason) => {
    const current = get().items.find((t) => t.id === id)
    if (!current || current.managed) return { ok: false, reason: '任务不存在' }
    const check = isLegalTransition(current.status, to)
    if (!check.ok) return check
    if (to === 'blocked' && !blockedReason?.trim()) {
      return { ok: false, reason: '移入 blocked 状态必须填写「等什么」' }
    }
    const prevSnapshot = current
    set((s) => ({
      items: s.items.map((t) =>
        t.id === id
          ? {
              ...t,
              status: to,
              blockedReason: to === 'blocked' ? blockedReason?.trim() : undefined,
              updatedAt: '刚刚',
            }
          : t,
      ),
    }))
    api.patchTask(id, { status: to, blockedReason }).then((res) => {
      if (res.ok && to === 'done' && current.status !== 'done') void useAppStore.getState().behavior('complete')
      if (!res.ok) {
        useAppStore.getState().pushToast({message:'任务状态更新失败',variant:'warn'})
        set((s) => ({
          items: s.items.map((t) => (t.id === id ? prevSnapshot : t)),
        }))
      }
    }).catch(() => {})
    return { ok: true }
  },

  removeTask: async (id) => {
    if (await api.deleteTask(id)) await get().hydrate()
    else useAppStore.getState().pushToast({message:'任务删除失败',variant:'warn'})
  },
}))
