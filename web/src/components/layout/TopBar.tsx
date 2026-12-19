import {
  BellOff,
  Camera,
  Command,
  Cpu,
  Mic,
  Minimize2,
  Monitor,
  Square,
  Zap,
} from 'lucide-react'
import { useAppStore } from '../../stores/appStore'
import { useSessionStore } from '../../stores/sessionStore'
import { usePetStore } from '../../stores/petStore'
import { usePerceptionStore } from '../../stores/perceptionStore'
import { cn } from '../../lib/utils'

const PAGE_TITLES: Record<string, string> = {
  home: '工作台',
  conversation: '会话',
  personality: '性格',
  memory: '记忆',
  tasks: '任务',
  privacy: '隐私',
  settings: '设置',
  inference: '推理观测',
}

export function TopBar() {
  const route = useAppStore((s) => s.route)
  const dnd = useAppStore((s) => s.dnd)
  const toggleDnd = useAppStore((s) => s.toggleDnd)
  const health = useAppStore((s) => s.health)
  const setCommandOpen = useAppStore((s) => s.setCommandOpen)
  const setDashboardVisible = useAppStore((s) => s.setDashboardVisible)
  const setRoute = useAppStore((s) => s.setRoute)
  const pushToast = useAppStore((s) => s.pushToast)

  const streaming = useSessionStore((s) => s.streaming)
  const lastTtftMs = useSessionStore((s) => s.lastTtftMs)
  const where = useSessionStore((s) => s.where)
  const interruptStream = useSessionStore((s) => s.interruptStream)

  const setPetState = usePetStore((s) => s.setState)

  const camActive = usePerceptionStore(s => s.camera.active && !s.pausedAll)
  const scrActive = usePerceptionStore(s => s.screen.active && !s.pausedAll)
  const micActive = usePerceptionStore(s => s.mic.active && !s.pausedAll)

  return (
    <header className="relative z-30 flex h-[56px] shrink-0 items-center justify-between border-b border-border bg-bg/85 px-6 backdrop-blur-md">
      {/* Left: Page title + subtle shortcut hint */}
      <div className="flex items-center gap-4">
        <h1 className="text-[15px] font-semibold tracking-tight text-text-1">
          {PAGE_TITLES[route] || 'Deskstaff'}
        </h1>

        {streaming && (
          <button
            type="button"
            onClick={interruptStream}
            className="inline-flex items-center gap-1.5 rounded-full border border-warn/35 bg-warn-soft px-2.5 py-1 text-[11px] font-medium text-warn transition-colors hover:bg-warn/20"
          >
            <Square className="h-2.5 w-2.5 fill-current" />
            停止生成 · Esc
          </button>
        )}
      </div>

      {/* Right: Single clean status strip (perception, model, local/cloud, latency, DND, Cmd+K, collapse to pet) */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => setRoute('settings')}
          title="浏览器采集 · 点击管理权限"
          className="hidden h-8 items-center gap-2 rounded-full border border-border bg-surface px-2.5 text-[11px] text-text-3 transition-colors hover:border-border-strong hover:text-text-1 lg:flex"
        >
          <span className={cn('inline-flex items-center gap-1', camActive && 'text-accent')}>
            <Camera className="h-3 w-3" strokeWidth={1.8} />
            <span>{camActive ? '1s' : '关'}</span>
          </span>
          <span className="h-2.5 w-px bg-border" />
          <span className={cn('inline-flex items-center gap-1', scrActive && 'text-accent')}>
            <Monitor className="h-3 w-3" strokeWidth={1.8} />
            <span>{scrActive ? '1s' : '关'}</span>
          </span>
          <span className="h-2.5 w-px bg-border" />
          <span className={cn('inline-flex items-center gap-1', micActive && 'text-accent')}>
            <Mic className="h-3 w-3" strokeWidth={1.8} />
            <span>{micActive ? 'LIVE' : '关'}</span>
          </span>
        </button>

        <div className="hidden items-center gap-3 rounded-full border border-border bg-surface px-3 py-1 text-[12px] text-text-2 md:flex tabular-nums">
          <span className="inline-flex items-center gap-1.5">
            <Cpu className="h-3.5 w-3.5 text-accent" strokeWidth={1.75} />
            <span className="text-text-1">{health.model}</span>
          </span>
          <span className="h-3 w-px bg-border" />
          <span className="inline-flex items-center gap-1.5">
            <span
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                !health.ok ? 'bg-text-3' : where === 'cloud' ? 'bg-warn' : 'bg-accent',
              )}
            />
            <span>{where === 'cloud' ? '脱敏出网' : health.ok ? 'N1X' : health.model === '检查模型中' ? '连接中' : '离线'}</span>
          </span>
          <span className="h-3 w-px bg-border" />
          <span className="inline-flex items-center gap-1 text-text-2">
            <Zap className="h-3 w-3 text-text-3" strokeWidth={1.75} />
            {lastTtftMs ? lastTtftMs + 'ms' : '—'}
          </span>
        </div>

        {/* Command Palette Trigger */}
        <button
          type="button"
          onClick={() => setCommandOpen(true)}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:bg-surface-2 hover:text-text-1"
          title="命令面板 (⌘/Ctrl+K)"
        >
          <Command className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span className="hidden sm:inline tabular-nums">K</span>
        </button>

        {/* DND toggle */}
        <button
          type="button"
          onClick={() => {
            toggleDnd()
            const next = !dnd
            setPetState(next ? 'sleep' : 'idle')
            pushToast({
              message: next ? '已开启勿扰模式，挂件进入 sleep' : '已关闭勿扰模式',
              variant: 'info',
            })
          }}
          className={cn(
            'inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[12px] font-medium transition-colors',
            dnd
              ? 'border-warn/35 bg-warn-soft text-warn'
              : 'border-border bg-surface text-text-2 hover:border-border-strong hover:bg-surface-2 hover:text-text-1',
          )}
          title="勿扰模式"
        >
          <BellOff className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span className="hidden lg:inline">{dnd ? '勿扰中' : '勿扰'}</span>
        </button>

        {/* Collapse dashboard to reveal desktop pet */}
        <button
          type="button"
          onClick={() => setDashboardVisible(false)}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:bg-surface-2 hover:text-text-1"
          title="收起面板，仅保留桌面挂件"
        >
          <Minimize2 className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
      </div>
    </header>
  )
}
