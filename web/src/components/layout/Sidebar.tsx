import {
  Activity,
  Clapperboard,
  Brain,
  Home,
  KanbanSquare,
  MessageSquare,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react'
import type { NavRoute } from '../../types'
import { useAppStore } from '../../stores/appStore'
import { usePrivacyStore } from '../../stores/privacyStore'
import { useTasksStore } from '../../stores/tasksStore'
import { Portrait } from '../shared/Portrait'
import { cn } from '../../lib/utils'

const NAV_ITEMS: Array<{ id: NavRoute; label: string; icon: typeof Home; shortcut: string }> = [
  { id: 'home', label: '工作台', icon: Home, shortcut: '1' },
  { id: 'conversation', label: '会话', icon: MessageSquare, shortcut: '2' },
  { id: 'personality', label: '性格', icon: SlidersHorizontal, shortcut: '3' },
  { id: 'memory', label: '记忆', icon: Brain, shortcut: '4' },
  { id: 'tasks', label: '任务', icon: KanbanSquare, shortcut: '5' },
  { id: 'privacy', label: '隐私', icon: ShieldCheck, shortcut: '6' },
  { id: 'inference', label: '推理观测', icon: Activity, shortcut: '8' },
  { id: 'settings', label: '设置', icon: Settings, shortcut: '7' },
]

export function Sidebar() {
  const route = useAppStore((s) => s.route)
  const setRoute = useAppStore((s) => s.setRoute)
  const hired = useAppStore((s) => s.hiredPersona)
  const toneMode = useAppStore((s) => s.toneMode)

  const blockedCount = useTasksStore((s) => s.items.filter((t) => t.status === 'blocked').length)
  const auditCount = usePrivacyStore((s) => s.audits.filter((a) => a.status === 'masked').length)

  return (
    <aside className="flex h-full w-[220px] shrink-0 flex-col border-r border-border bg-bg/95 px-3 py-4 select-none">
      {/* Brand mark aligned with banner.svg */}
      <div className="mb-6 flex items-center gap-2.5 px-2.5">
        <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-white/10 bg-gradient-to-br from-primary to-accent/80">
          <span className="h-2.5 w-2.5 rotate-45 rounded-[2px] border-[1.75px] border-white" />
        </div>
        <div className="min-w-0">
          <div className="text-[14px] font-semibold tracking-tight text-text-1 leading-tight">
            Deskstaff
          </div>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex flex-1 flex-col gap-0.5" aria-label="主导航">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon
          const active = route === item.id
          const badge =
            item.id === 'tasks' && blockedCount > 0
              ? { text: String(blockedCount), warn: true }
              : item.id === 'privacy' && auditCount > 0
                ? { text: String(auditCount), warn: false }
                : null

          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setRoute(item.id)}
              className={cn(
                'group flex items-center justify-between rounded-[10px] px-2.5 py-2 text-[13px] font-medium transition-colors',
                active
                  ? 'bg-surface-2 text-text-1 border border-border-strong'
                  : 'border border-transparent text-text-2 hover:bg-white/[0.04] hover:text-text-1',
              )}
            >
              <span className="flex items-center gap-2.5">
                <Icon
                  className={cn(
                    'h-[16px] w-[16px] transition-colors',
                    active ? 'text-primary' : 'text-text-3 group-hover:text-text-2',
                  )}
                  strokeWidth={1.65}
                />
                <span>{item.label}</span>
              </span>
              {badge ? (
                <span
                  className={cn(
                    'rounded-full px-1.5 py-0.5 text-[10px] font-medium leading-none tabular-nums',
                    badge.warn
                      ? 'bg-warn-soft text-warn'
                      : 'bg-white/[0.06] text-text-2',
                  )}
                >
                  {badge.text}
                </span>
              ) : (
                <span className="text-[10px] text-text-3 opacity-0 transition-opacity group-hover:opacity-60 tabular-nums">
                  {item.shortcut}
                </span>
              )}
            </button>
          )
        })}
        <a href="?demo=morning" target="_blank" rel="noopener" className="mt-3 flex items-center gap-2 rounded-lg bg-primary-soft px-3 py-2 text-[13px] text-[#b9aeff] hover:bg-surface-3">
          <Clapperboard size={16}/>早间演示
        </a>
      </nav>

      {/* Active staff profile pinned at bottom (no overlap!) */}
      {hired && (
        <div className="mt-4 border-t border-border pt-3">
          <button
            type="button"
            onClick={() => setRoute('personality')}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-2 py-2 text-left transition-colors hover:bg-surface-2"
          >
            <Portrait
              id={hired.id}
              bg={hired.avatarBg}
              className="h-8 w-8 rounded-lg border border-border-strong"
            />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5">
                <span className="truncate text-[13px] font-medium text-text-1">
                  {hired.name}
                </span>
                <span className="text-[10px] text-text-3">{hired.mbti}</span>
              </div>
              <div className="truncate text-[11px] text-text-3">
                {toneMode === 'serious'
                  ? '临时收敛'
                  : toneMode === 'relaxed'
                    ? '临时放松'
                    : hired.personalityType}
              </div>
            </div>
          </button>
        </div>
      )}
    </aside>
  )
}
