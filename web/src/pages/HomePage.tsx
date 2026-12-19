import { useMemo, useState } from 'react'
import { ArrowRight, ArrowUpRight, Brain, Clock, CornerDownLeft, ShieldCheck } from 'lucide-react'
import { useAppStore } from '../stores/appStore'
import { useTasksStore } from '../stores/tasksStore'
import { useMemoryStore } from '../stores/memoryStore'
import { usePrivacyStore } from '../stores/privacyStore'
import { useSessionStore } from '../stores/sessionStore'
import { greetingByHour } from '../lib/utils'

export function HomePage() {
  const hired = useAppStore((s) => s.hiredPersona)
  const prefs = useAppStore((s) => s.prefs)
  const savedMinutes = useAppStore((s) => s.savedMinutesToday)
  const setRoute = useAppStore((s) => s.setRoute)

  const tasks = useTasksStore((s) => s.items)
  const addedToday = useMemoryStore((s) => s.addedToday)
  const outboundCount = usePrivacyStore((s) => s.audits.filter((a) => a.status === 'masked').length)
  const sendUserMessage = useSessionStore((s) => s.sendUserMessage)

  const [input, setInput] = useState('')

  // Per design doc §4.2: blocked priority, max 3 items
  const topThree = useMemo(() => {
    const open = tasks.filter((t) => t.status !== 'done')
    const weight = (s: string) => (s === 'blocked' ? 0 : s === 'active' ? 1 : 2)
    return [...open].sort((a, b) => weight(a.status) - weight(b.status)).slice(0, 3)
  }, [tasks])

  const submitQuickChat = () => {
    const q = input.trim()
    if (!q) return
    setInput('')
    setRoute('conversation')
    sendUserMessage(q)
  }

  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 py-2">
      {/* Greeting header */}
      <div className="flex items-end justify-between gap-4">
        <div>
          <h2 className="text-[26px] font-semibold leading-[1.25] tracking-[-0.02em] text-text-1">
            {greetingByHour()} · 今天 {topThree.length} 件事
          </h2>
          <p className="mt-1.5 text-[13.5px] text-text-2">
            {hired ? `${hired.name} 在线` : 'Deskstaff 在线'}
            {prefs.callName && prefs.callName !== '你' ? `，${prefs.callName}` : ''}
          </p>
        </div>
      </div>

      {/* Today's 3 things */}
      <section className="card divide-y divide-border overflow-hidden">
        {topThree.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 px-6 py-10 text-center">
            <p className="text-[13.5px] text-text-2">今天没有待处理事项。</p>
            <button
              type="button"
              onClick={() => setRoute('tasks')}
              className="rounded-lg border border-border-strong bg-surface-2 px-3.5 py-1.5 text-[12.5px] text-text-1 transition-colors hover:border-primary/50"
            >
              前往任务看板
            </button>
          </div>
        ) : (
          topThree.map((task) => {
            const isBlocked = task.status === 'blocked'
            const actionLabel = isBlocked ? (task.title.includes('报价') ? '查看' : '继续') : '准备'
            return (
              <div
                key={task.id}
                className="group flex items-center justify-between gap-4 px-5 py-4 transition-colors hover:bg-surface-2/70"
              >
                <div className="flex min-w-0 items-start gap-3.5">
                  <span
                    className={`mt-2 h-2 w-2 shrink-0 rounded-full ${
                      isBlocked ? 'bg-warn' : 'bg-accent'
                    }`}
                  />
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[14.5px] font-medium text-text-1">
                        {task.title}
                      </span>
                      {task.dueLabel && (
                        <span className="shrink-0 text-[11.5px] text-text-3 tabular-nums">
                          {task.dueLabel}
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 truncate text-[12.5px] text-text-2">
                      {task.blockedReason || task.step}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setRoute('conversation')
                    sendUserMessage(
                      actionLabel === '查看'
                        ? `查看「${task.title}」的差异点`
                        : actionLabel === '继续'
                          ? `继续推进「${task.title}」`
                          : `帮我准备「${task.title}」`,
                    )
                  }}
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border-strong bg-surface-2 px-3 py-1.5 text-[12.5px] font-medium text-text-1 transition-colors hover:border-primary/60 hover:bg-primary-soft"
                >
                  <span>{actionLabel}</span>
                  <ArrowRight className="h-3.5 w-3.5 text-text-3 group-hover:text-text-1" strokeWidth={1.75} />
                </button>
              </div>
            )
          })
        )}
      </section>

      {/* 3 crisp tabular-nums data cards */}
      <section className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <button
          type="button"
          onClick={() => setRoute('memory')}
          className="card card-hover group flex flex-col justify-between p-4 text-left"
        >
          <div className="flex items-center justify-between text-[12px] text-text-2">
            <span className="inline-flex items-center gap-1.5">
              <Brain className="h-3.5 w-3.5 text-accent" strokeWidth={1.75} />
              今日记忆
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-text-3 opacity-0 transition-opacity group-hover:opacity-100" />
          </div>
          <div className="mt-3 text-[26px] font-semibold tracking-tight text-text-1 tabular-nums">
            +{addedToday}
            <span className="ml-1 text-[13px] font-normal text-text-3">条</span>
          </div>
        </button>

        {/* Clickable direct entry to Privacy Audit per design doc §4.2 */}
        <button
          type="button"
          onClick={() => setRoute('privacy')}
          className="card card-hover group flex flex-col justify-between p-4 text-left hover:border-warn/40"
        >
          <div className="flex items-center justify-between text-[12px] text-text-2">
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="h-3.5 w-3.5 text-warn" strokeWidth={1.75} />
              今日出网
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-text-3 opacity-0 transition-opacity group-hover:opacity-100" />
          </div>
          <div className="mt-3 flex items-baseline justify-between">
            <span className="text-[26px] font-semibold tracking-tight text-text-1 tabular-nums">
              {outboundCount}
              <span className="ml-1 text-[13px] font-normal text-text-3">次</span>
            </span>
            <span className="text-[11px] text-warn/90">查看脱敏对照</span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setRoute('tasks')}
          className="card card-hover group flex flex-col justify-between p-4 text-left"
        >
          <div className="flex items-center justify-between text-[12px] text-text-2">
            <span className="inline-flex items-center gap-1.5">
              <Clock className="h-3.5 w-3.5 text-primary" strokeWidth={1.75} />
              省下的时间
            </span>
            <ArrowUpRight className="h-3.5 w-3.5 text-text-3 opacity-0 transition-opacity group-hover:opacity-100" />
          </div>
          <div className="mt-3 text-[26px] font-semibold tracking-tight text-text-1 tabular-nums">
            {savedMinutes}
            <span className="ml-1 text-[13px] font-normal text-text-3">分钟</span>
          </div>
        </button>
      </section>

      {/* Unified calm prompt bar */}
      <section className="card p-2 transition-colors focus-within:border-primary/60">
        <div className="flex items-center gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                submitQuickChat()
              }
            }}
            placeholder="说点什么… 例如「这个再改一下」「帮我把三份竞品整理成对比表」"
            className="flex-1 bg-transparent px-3 py-2 text-[14px] text-text-1 placeholder:text-text-3 focus:outline-none"
          />
          <button
            type="button"
            onClick={submitQuickChat}
            className="inline-flex h-9 items-center gap-1.5 rounded-[9px] bg-primary px-3.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#7b6cf0]"
          >
            <CornerDownLeft className="h-3.5 w-3.5" strokeWidth={1.85} />
            发送
          </button>
        </div>
      </section>

      {/* Subtle shortcut row */}
      <div className="flex flex-wrap items-center gap-2 text-[12px] text-text-3">
        <span>快捷试试：</span>
        {[
          '这个再改一下对比表',
          '帮我把这三份竞品资料整理成对比表',
          '别嬉皮笑脸的，严肃一点',
          '我下午几点开会？',
        ].map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => {
              setRoute('conversation')
              sendUserMessage(q)
            }}
            className="rounded-full border border-border bg-surface px-2.5 py-1 text-[11.5px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
          >
            {q}
          </button>
        ))}
      </div>
    </div>
  )
}
