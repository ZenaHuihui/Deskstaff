import { useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Activity,
  Brain,
  Home,
  KanbanSquare,
  MessageSquare,
  Moon,
  Search,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Zap,
} from 'lucide-react'
import { useAppStore } from '../../stores/appStore'
import { usePetStore } from '../../stores/petStore'
import { useSessionStore } from '../../stores/sessionStore'

interface CmdItem {
  id: string
  group: string
  label: string
  hint?: string
  icon: typeof Home
  action: () => void
}

export function CommandPalette() {
  const open = useAppStore((s) => s.commandOpen)
  const setOpen = useAppStore((s) => s.setCommandOpen)
  const setRoute = useAppStore((s) => s.setRoute)
  const toggleDnd = useAppStore((s) => s.toggleDnd)
  const resetToOnboarding = useAppStore((s) => s.resetToOnboarding)
  const interrupt = useSessionStore((s) => s.interruptStream)
  const setPetState = usePetStore((s) => s.setState)

  const [query, setQuery] = useState('')
  const [activeIdx, setActiveIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  const commands = useMemo<CmdItem[]>(
    () => [
      { id: 'go_home', group: '导航', label: '工作台', icon: Home, action: () => setRoute('home') },
      { id: 'go_chat', group: '导航', label: '会话', icon: MessageSquare, action: () => setRoute('conversation') },
      { id: 'go_personality', group: '导航', label: '性格', icon: SlidersHorizontal, action: () => setRoute('personality') },
      { id: 'go_memory', group: '导航', label: '记忆', icon: Brain, action: () => setRoute('memory') },
      { id: 'go_tasks', group: '导航', label: '任务', icon: KanbanSquare, action: () => setRoute('tasks') },
      { id: 'go_privacy', group: '导航', label: '隐私', icon: ShieldCheck, action: () => setRoute('privacy') },
      { id: 'go_inference', group: '导航', label: '推理观测', icon: Activity, action: () => setRoute('inference') },
      { id: 'go_settings', group: '导航', label: '设置', icon: Settings, action: () => setRoute('settings') },
      {
        id: 'act_interrupt',
        group: '动作',
        label: '打断输出',
        hint: 'Esc',
        icon: Zap,
        action: () => interrupt(),
      },
      {
        id: 'act_dnd',
        group: '动作',
        label: '切换勿扰',
        icon: Moon,
        action: () => {
          toggleDnd()
          setPetState(useAppStore.getState().dnd ? 'sleep' : 'idle')
        },
      },
      {
        id: 'act_rehire',
        group: '动作',
        label: '炒掉当前 Staff 并重新面试',
        icon: SlidersHorizontal,
        action: () => resetToOnboarding(),
      },
    ],
    [interrupt, resetToOnboarding, setPetState, setRoute, toggleDnd],
  )

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return commands
    return commands.filter(
      (c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q),
    )
  }, [commands, query])

  useEffect(() => {
    if (open) {
      setQuery('')
      setActiveIdx(0)
      window.setTimeout(() => inputRef.current?.focus(), 20)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setActiveIdx((i) => (i + 1) % Math.max(filtered.length, 1))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setActiveIdx((i) => (i - 1 + Math.max(filtered.length, 1)) % Math.max(filtered.length, 1))
      } else if (e.key === 'Enter' && filtered[activeIdx]) {
        e.preventDefault()
        filtered[activeIdx].action()
        setOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activeIdx, filtered, open, setOpen])

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.14 }}
          className="fixed inset-0 z-[100] flex items-start justify-center bg-black/60 pt-[14vh] p-4 backdrop-blur-sm"
          onClick={() => setOpen(false)}
        >
          <motion.div
            initial={{ opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -6, scale: 0.98 }}
            transition={{ duration: 0.16, ease: [0.2, 0.8, 0.2, 1] }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[520px] overflow-hidden rounded-[12px] border border-border-strong bg-surface shadow-overlay"
          >
            <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
              <Search className="h-4 w-4 text-text-3" strokeWidth={1.75} />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value)
                  setActiveIdx(0)
                }}
                placeholder="输入页面或动作…"
                className="flex-1 bg-transparent text-[14px] text-text-1 placeholder:text-text-3 focus:outline-none"
              />
              <span className="rounded border border-border px-1.5 py-0.5 text-[10px] text-text-3">
                ESC
              </span>
            </div>

            <div className="max-h-[320px] overflow-y-auto p-1.5">
              {filtered.length === 0 ? (
                <div className="px-3 py-8 text-center text-[13px] text-text-3">
                  未找到匹配命令
                </div>
              ) : (
                filtered.map((cmd, idx) => {
                  const Icon = cmd.icon
                  const active = idx === activeIdx
                  return (
                    <button
                      key={cmd.id}
                      type="button"
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => {
                        cmd.action()
                        setOpen(false)
                      }}
                      className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-[13px] transition-colors ${
                        active ? 'bg-surface-2 text-text-1' : 'text-text-2'
                      }`}
                    >
                      <span className="flex items-center gap-2.5">
                        <Icon
                          className={`h-4 w-4 ${active ? 'text-primary' : 'text-text-3'}`}
                          strokeWidth={1.75}
                        />
                        <span>{cmd.label}</span>
                      </span>
                      <span className="text-[11px] text-text-3">{cmd.hint || cmd.group}</span>
                    </button>
                  )
                })
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
