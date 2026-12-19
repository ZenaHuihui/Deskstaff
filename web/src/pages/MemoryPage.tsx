import { useEffect, useState } from 'react'
import { Check, EyeOff, Pencil, Plus, Search, Trash2, X } from 'lucide-react'
import type { MemoryItem, MemoryLayer } from '../types'
import { useMemoryStore } from '../stores/memoryStore'
import { useAppStore } from '../stores/appStore'
import { api } from '../lib/api'
import { cn } from '../lib/utils'

const COLUMNS: Array<{ layer: MemoryLayer; title: string; subtitle: string; dot: string }> = [
  { layer: 'semantic', title: '语义记忆', subtitle: '偏好 · 习惯 · 忌讳', dot: 'bg-accent' },
  { layer: 'episodic', title: '情景记忆', subtitle: '经历 · 日程 · 上下文', dot: 'bg-primary' },
  { layer: 'persona', title: '人格记忆', subtitle: '风格纠偏 · 语气养成', dot: 'bg-[#b4a9ff]' },
]

export function MemoryPage() {
  const items = useMemoryStore((s) => s.items)
  const query = useMemoryStore((s) => s.query)
  const setQuery = useMemoryStore((s) => s.setQuery)
  const searchRemote = useMemoryStore((s) => s.searchRemote)
  const addMemory = useMemoryStore((s) => s.addMemory)
  const updateMemory = useMemoryStore((s) => s.updateMemory)
  const toggleMuted = useMemoryStore((s) => s.toggleMuted)
  const deleteWithUndo = useMemoryStore((s) => s.deleteWithUndo)
  const undoDelete = useMemoryStore((s) => s.undoDelete)
  const pushToast = useAppStore((s) => s.pushToast)

  const [editingId, setEditingId] = useState<string | null>(null)
  const [editDraft, setEditDraft] = useState('')
  const [newContent, setNewContent] = useState('')
  const [newLayer, setNewLayer] = useState<MemoryLayer>('semantic')
  const [showAdd, setShowAdd] = useState(false)

  const [saving, setSaving] = useState(false)
  useEffect(() => {
    const t = window.setTimeout(() => {
      searchRemote(query)
    }, 320)
    return () => window.clearTimeout(t)
  }, [query, searchRemote])

  const consolidate = async () => {
    setSaving(true)
    try {
      const result = await api.consolidate()
      if (result.error) throw new Error('部分记忆整理失败')
      await useMemoryStore.getState().hydrate()
      pushToast({message:'新增 ' + result.create + ' 条，更新 ' + result.update + ' 条'})
    } catch (err) {
      pushToast({message:err instanceof Error ? err.message : '整理失败',variant:'warn'})
    } finally { setSaving(false) }
  }

  const saveNew = async () => {
    if (saving || !newContent.trim()) return
    setSaving(true)
    try {
      if (!await addMemory(newLayer, newContent, '手动添加 · 本地库')) return
      setNewContent('')
      setShowAdd(false)
      pushToast({message:'已写入记忆库',variant:'success'})
    } finally { setSaving(false) }
  }

  const startEdit = (m: MemoryItem) => {
    setEditingId(m.id)
    setEditDraft(m.content)
  }

  const commitEdit = async () => {
    if (editingId && editDraft.trim()) {
      if (!await updateMemory(editingId, editDraft)) return
      pushToast({ message: '已更新记忆条目', variant: 'success' })
    }
    setEditingId(null)
  }

  const handleDelete = (m: MemoryItem) => {
    const removed = deleteWithUndo(m.id)
    if (!removed) return
    pushToast({
      message: `即将删除记忆：「${m.content.slice(0, 18)}${m.content.length > 18 ? '…' : ''}」`,
      variant: 'info',
      durationMs: 5000,
      undoLabel: '撤销',
      onUndo: () => {
        undoDelete(m.id)
      },
    })
  }

  return (
    <div className="mx-auto flex w-full max-w-[1060px] flex-col gap-5 py-2">
      {/* Header + natural language search */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[20px] font-semibold tracking-tight text-text-1">记忆库</h2>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex h-9 w-[240px] items-center gap-2 rounded-[10px] border border-border bg-surface px-3 transition-colors focus-within:border-primary/60 sm:w-[280px]">
            <Search className="h-3.5 w-3.5 text-text-3" strokeWidth={1.75} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="自然语言搜索，如「咖啡」"
              className="flex-1 bg-transparent text-[13px] text-text-1 placeholder:text-text-3 focus:outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="text-text-3 hover:text-text-1"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          <button type="button" disabled={saving} onClick={consolidate}
            className="h-9 rounded-[10px] border border-border px-3 text-[12.5px] text-text-2 hover:bg-surface-2">
            {saving ? '处理中…' : '从对话整理记忆'}
          </button>
          <button
            type="button"
            onClick={() => setShowAdd((v) => !v)}
            className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-primary px-3.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#7b6cf0]"
          >
            <Plus className="h-4 w-4" strokeWidth={1.85} />
            新增
          </button>
        </div>
      </div>

      {/* Inline add bar */}
      {showAdd && (
        <div className="card flex flex-wrap items-center gap-2 p-3">
          <select
            value={newLayer}
            onChange={(e) => setNewLayer(e.target.value as MemoryLayer)}
            className="h-9 rounded-lg border border-border bg-bg px-2.5 text-[12.5px] text-text-1 focus:outline-none"
          >
            <option value="semantic">语义记忆</option>
            <option value="episodic">情景记忆</option>
            <option value="persona">人格记忆</option>
          </select>
          <input
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) saveNew() }}
            placeholder="输入想让它长期记住的一句话…"
            className="h-9 min-w-[200px] flex-1 rounded-lg border border-border bg-bg px-3 text-[13px] text-text-1 placeholder:text-text-3 focus:border-primary/60 focus:outline-none"
          />
          <button
            type="button"
            disabled={saving}
            onClick={saveNew}
            className="h-9 rounded-lg bg-accent px-3.5 text-[12.5px] font-semibold text-[#061314]"
          >
            写入
          </button>
        </div>
      )}

      {/* 3 columns: Semantic / Episodic / Persona */}
      <div className="grid gap-4 lg:grid-cols-3">
        {COLUMNS.map((col) => {
          const list = items.filter((m) => m.layer === col.layer)
          return (
            <section key={col.layer} className="flex flex-col gap-2.5">
              <div className="flex items-center justify-between px-1">
                <div className="flex items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${col.dot}`} />
                  <h3 className="text-[13.5px] font-semibold text-text-1">{col.title}</h3>
                  <span className="text-[11.5px] text-text-3 tabular-nums">{list.length}</span>
                </div>
                <span className="text-[11px] text-text-3">{col.subtitle}</span>
              </div>

              <div className="space-y-2.5">
                {list.length === 0 ? (
                  <div className="card flex flex-col items-center justify-center gap-2 px-4 py-8 text-center">
                    <span className="text-[12.5px] text-text-3">
                      {query ? '无匹配记忆' : '暂无条目'}
                    </span>
                  </div>
                ) : (
                  list.map((m) => (
                    <div
                      key={m.id}
                      className={cn(
                        'card card-hover group relative p-3.5',
                        m.muted && 'opacity-50',
                      )}
                    >
                      {editingId === m.id ? (
                        <div className="space-y-2">
                          <textarea
                            rows={3}
                            value={editDraft}
                            onChange={(e) => setEditDraft(e.target.value)}
                            className="w-full resize-none rounded-lg border border-primary/60 bg-bg p-2 text-[13px] text-text-1 focus:outline-none"
                            autoFocus
                          />
                          <div className="flex justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="rounded-md border border-border px-2 py-1 text-[11.5px] text-text-2"
                            >
                              取消
                            </button>
                            <button
                              type="button"
                              onClick={commitEdit}
                              className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-[11.5px] font-medium text-white"
                            >
                              <Check className="h-3 w-3" />
                              保存
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <p className="text-[13.5px] leading-[1.55] text-text-1">{m.content}</p>
                          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-text-3 tabular-nums">
                            <span className="truncate">{m.source}</span>
                            <span>
                              置信 {Math.round(m.confidence * 100)}% · {m.lastHit}
                            </span>
                          </div>

                          {/* Hover actions: edit / delete / mute */}
                          <div className="absolute right-2 top-2 flex items-center gap-1 rounded-lg border border-border-strong bg-surface-2 p-0.5 opacity-0 transition-opacity group-hover:opacity-100">
                            <button
                              type="button"
                              onClick={() => startEdit(m)}
                              title="编辑"
                              className="rounded p-1 text-text-2 hover:bg-white/[0.08] hover:text-text-1"
                            >
                              <Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />
                            </button>
                            <button
                              type="button"
                              onClick={() => toggleMuted(m.id)}
                              title={m.muted ? '恢复权重' : '标记为不重要'}
                              className="rounded p-1 text-text-2 hover:bg-white/[0.08] hover:text-text-1"
                            >
                              <EyeOff className="h-3.5 w-3.5" strokeWidth={1.75} />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDelete(m)}
                              title="删除（5 秒可撤销）"
                              className="rounded p-1 text-text-2 hover:bg-warn-soft hover:text-warn"
                            >
                              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  ))
                )}
              </div>
            </section>
          )
        })}
      </div>
    </div>
  )
}
