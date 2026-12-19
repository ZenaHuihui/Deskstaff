import { create } from 'zustand'
import type { TaskItem, TaskStatus } from '../types'
import { INITIAL_TASKS } from '../data/mockData'
import { uid } from '../lib/utils'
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
  updateTaskStep: (id: string, step: string) => void
  removeTask: (id: string) => void
}

export const useTasksStore = create<TasksStoreState>((set, get) => ({
  items: INITIAL_TASKS,

  hydrate: async () => {
    const remote = await api.getTasks()
    if (remote && remote.length > 0) {
      set({ items: remote })
    }
  },

  addTask: (title, status = 'draft', step = '待拆解执行步骤') => {
    const t = title.trim()
    if (!t) return
    const item: TaskItem = {
      id: uid('task'),
      title: t,
      status,
      step,
      dueLabel: '今日',
      priority: 'normal',
      updatedAt: '刚刚',
    }
    set((s) => ({ items: [item, ...s.items] }))
    api.createTask({ title: t, status, step }).then((saved) => {
      if (saved?.id) {
        set((s) => ({
          items: s.items.map((x) => (x.id === item.id ? { ...x, ...saved } : x)),
        }))
      }
    }).catch(() => {})
  },

  moveTask: (id, to, blockedReason) => {
    const current = get().items.find((t) => t.id === id)
    if (!current) return { ok: false, reason: '任务不存在' }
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
    // Sync to backend; only revert if backend explicitly rejects transition
    api.patchTask(id, { status: to, blockedReason }).then((res) => {
      if (res.reached && !res.ok) {
        set((s) => ({
          items: s.items.map((t) => (t.id === id ? prevSnapshot : t)),
        }))
      }
    }).catch(() => {})
    return { ok: true }
  },

  updateTaskStep: (id, step) =>
    set((s) => ({
      items: s.items.map((t) => (t.id === id ? { ...t, step, updatedAt: '刚刚' } : t)),
    })),

  removeTask: (id) => set((s) => ({ items: s.items.filter((t) => t.id !== id) })),
}))
