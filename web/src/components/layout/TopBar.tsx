import { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  BellOff,
  Camera,
  Command,
  Cpu,
  FlaskConical,
  Mic,
  Minimize2,
  Monitor,
  Square,
  Zap,
} from 'lucide-react'
import { useAppStore } from '../../stores/appStore'
import { useSessionStore } from '../../stores/sessionStore'
import { usePetStore } from '../../stores/petStore'
import { usePrivacyStore } from '../../stores/privacyStore'
import { useMemoryStore } from '../../stores/memoryStore'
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
}

export function TopBar() {
  const route = useAppStore((s) => s.route)
  const dnd = useAppStore((s) => s.dnd)
  const toggleDnd = useAppStore((s) => s.toggleDnd)
  const health = useAppStore((s) => s.health)
  const setCommandOpen = useAppStore((s) => s.setCommandOpen)
  const setDashboardVisible = useAppStore((s) => s.setDashboardVisible)
  const setRoute = useAppStore((s) => s.setRoute)
  const setTimelineOpen = useAppStore((s) => s.setTimelineOpen)
  const timelineOpen = useAppStore((s) => s.timelineOpen)
  const pushToast = useAppStore((s) => s.pushToast)

  const streaming = useSessionStore((s) => s.streaming)
  const lastTtftMs = useSessionStore((s) => s.lastTtftMs)
  const where = useSessionStore((s) => s.where)
  const interruptStream = useSessionStore((s) => s.interruptStream)
  const sendUserMessage = useSessionStore((s) => s.sendUserMessage)

  const petState = usePetStore((s) => s.state)
  const setPetState = usePetStore((s) => s.setState)
  const showBubble = usePetStore((s) => s.showBubble)

  const sourceMode = usePerceptionStore((s) => s.sourceMode)
  const camActive = usePerceptionStore((s) =>
    s.sourceMode === 'backend'
      ? s.backendConnected && s.backendPermissions.camera.active
      : s.camera.active && !s.pausedAll,
  )
  const scrActive = usePerceptionStore((s) =>
    s.sourceMode === 'backend'
      ? s.backendConnected && s.backendPermissions.screen.active
      : s.screen.active && !s.pausedAll,
  )
  const micActive = usePerceptionStore((s) =>
    s.sourceMode === 'backend'
      ? s.backendConnected && s.backendPermissions.mic.active
      : s.mic.active && !s.pausedAll,
  )

  const [demoOpen, setDemoOpen] = useState(false)

  const triggerDemo = (kind: 'morning' | 'stuck' | 'delegate' | 'alert' | 'sleep' | 'wake') => {
    setDemoOpen(false)
    if (kind === 'morning') {
      setPetState('speaking')
      showBubble({
        text: '早。三件事：方案第 6–7 页待定、报价待确认、14:00 线上评审。',
        source: 'calendar',
        expandable: true,
      })
      pushToast({ message: '已触发挂件晨间播报', variant: 'info' })
    } else if (kind === 'stuck') {
      setPetState('alert')
      showBubble({
        text: '这一页停了 8 分钟，要理一下对比维度吗？',
        source: 'screen',
        isAlert: true,
        actions: [
          {
            label: '理一下',
            primary: true,
            onClick: () => {
              setRoute('conversation')
              sendUserMessage('这个再改一下对比表', { source: 'screen' })
            },
          },
          {
            label: '不用',
            onClick: () => setPetState('idle'),
          },
        ],
      })
    } else if (kind === 'delegate') {
      setRoute('conversation')
      sendUserMessage('帮我把这三份竞品资料整理成对比表，下午开会要用', { withCloud: true })
    } else if (kind === 'alert') {
      setPetState('alert')
      showBubble({
        text: '竞品复核需脱敏出网 1,246 字至云端 A，是否放行？',
        source: 'cloud',
        isAlert: true,
        actions: [
          {
            label: '查看脱敏对照',
            primary: true,
            onClick: () => {
              const latest = usePrivacyStore.getState().audits[0]
              if (latest) usePrivacyStore.getState().selectAudit(latest.id)
              setRoute('privacy')
              setPetState('idle')
            },
          },
          {
            label: '改用本地',
            onClick: () => {
              setPetState('idle')
              pushToast({ message: '已回落本地 12B 执行，零出网', variant: 'success' })
            },
          },
        ],
      })
    } else if (kind === 'sleep') {
      setPetState('sleep')
      pushToast({ message: '已模拟离开桌前，挂件进入休眠', variant: 'info' })
    } else if (kind === 'wake') {
      setPetState('idle')
      useMemoryStore.getState().addMemory('episodic', '用户回到桌前，恢复主动协作', '摄像头 · user_present')
      showBubble({ text: '回来啦。上午资料已就绪，要继续吗？', source: 'memory' })
    }
  }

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

      {/* Right: Single clean status strip (perception, model, local/cloud, latency, DND, Cmd+K, demo popover, collapse to pet) */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => setRoute('settings')}
          title={`当前模式：${sourceMode === 'backend' ? '本地后端直采' : '浏览器兜底'} · 点击管理权限`}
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
                where === 'cloud' ? 'bg-warn' : 'bg-accent',
              )}
            />
            <span>{where === 'cloud' ? '脱敏出网' : '纯本地'}</span>
          </span>
          <span className="h-3 w-px bg-border" />
          <span className="inline-flex items-center gap-1 text-text-2">
            <Zap className="h-3 w-3 text-text-3" strokeWidth={1.75} />
            {lastTtftMs}ms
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

        {/* Demo scenario trigger popover (replaces old overlapping bottom dock!) */}
        <div className="relative">
          <button
            type="button"
            onClick={() => setDemoOpen((v) => !v)}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[12px] font-medium transition-colors',
              demoOpen
                ? 'border-primary/40 bg-primary-soft text-text-1'
                : 'border-border bg-surface text-text-2 hover:border-border-strong hover:bg-surface-2 hover:text-text-1',
            )}
            title="演示事件触发器"
          >
            <FlaskConical className="h-3.5 w-3.5" strokeWidth={1.75} />
            <span className="hidden sm:inline">演示触发</span>
          </button>

          <AnimatePresence>
            {demoOpen && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.97 }}
                transition={{ duration: 0.14 }}
                className="absolute right-0 top-10 z-50 w-[232px] rounded-[12px] border border-border-strong bg-surface p-1.5 shadow-overlay"
              >
                <div className="px-2.5 py-1.5 text-[11px] font-medium text-text-3">
                  模拟事件（挂件当前：{petState}）
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setDemoOpen(false)
                    setTimelineOpen(!timelineOpen)
                  }}
                  className="mb-1 flex w-full items-center justify-between rounded-lg border border-primary/35 bg-primary-soft px-2.5 py-2 text-left text-[12.5px] font-medium text-text-1 transition-colors hover:bg-primary/25"
                >
                  <span>{timelineOpen ? '收起剧本：早间开工' : '剧本：早间开工'}</span>
                </button>
                <div className="my-1 h-px bg-border" />
                {[
                  { id: 'morning', label: '播报今日三件事' },
                  { id: 'stuck', label: '触发卡壳主动问询' },
                  { id: 'delegate', label: '派发脱敏云端对比任务' },
                  { id: 'alert', label: '弹出出网授权提醒' },
                  { id: 'sleep', label: '模拟离开桌前 → 休眠' },
                  { id: 'wake', label: '模拟回到桌前 → 唤醒' },
                ].map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => triggerDemo(item.id as 'morning')}
                    className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-[12.5px] text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
                  >
                    <span>{item.label}</span>
                  </button>
                ))}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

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
