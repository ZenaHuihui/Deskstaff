import { useState } from 'react'
import { Bell, Cpu, Download, Keyboard, Palette, RotateCcw } from 'lucide-react'
import type { BuiltinSkin } from '../types'
import { useAppStore } from '../stores/appStore'
import { usePrivacyStore } from '../stores/privacyStore'
import { useTasksStore } from '../stores/tasksStore'
import { useMemoryStore } from '../stores/memoryStore'
import { useSessionStore } from '../stores/sessionStore'
import { usePerceptionStore } from '../stores/perceptionStore'
import { PerceptionPanel } from '../components/shared/PerceptionPanel'
import { cn } from '../lib/utils'

const SKINS: Array<{ id: BuiltinSkin; name: string; primary: string; accent: string }> = [
  { id: 'obsidian', name: '黑曜紫', primary: '#6C5CE7', accent: '#22E0D0' },
  { id: 'slate', name: '深板蓝', primary: '#5E81F4', accent: '#38D9A9' },
  { id: 'graphite', name: '暖石墨', primary: '#8B7BFF', accent: '#F0B46B' },
  { id: 'emerald', name: '冷松绿', primary: '#22C5A6', accent: '#86EFAC' },
]

export function SettingsPage() {
  const skin = useAppStore((s) => s.skin)
  const setSkin = useAppStore((s) => s.setSkin)
  const ttft = useSessionStore(s => s.lastTtftMs)
  const total = useSessionStore(s => s.lastTotalMs)
  const health = useAppStore((s) => s.health)
  const prefs = useAppStore((s) => s.prefs)
  const updatePrefs = useAppStore((s) => s.updatePrefs)
  const resetToOnboarding = useAppStore((s) => s.resetToOnboarding)
  const pushToast = useAppStore((s) => s.pushToast)
  const [notifPerm, setNotifPerm] = useState<string>(() =>
    typeof window !== 'undefined' && 'Notification' in window ? Notification.permission : 'unsupported',
  )

  const handleExportLogs = () => {
    const payload = {
      exportedAt: new Date().toISOString(),
      health: useAppStore.getState().health,
      prefs: useAppStore.getState().prefs,
      permissions: usePerceptionStore.getState().backendPermissions,
      privacyPolicy: usePrivacyStore.getState().policy,
      audits: usePrivacyStore.getState().audits,
      tasks: useTasksStore.getState().items,
      memories: useMemoryStore.getState().items,
      messages: useSessionStore.getState().messages,
    }
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `deskstaff-logs-${new Date().toISOString().slice(0, 10)}.json`
    a.click()
    URL.revokeObjectURL(url)
    pushToast({ message: '已下载本地运行与审计日志 JSON', variant: 'success' })
  }

  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5 py-2">
      <div>
        <h2 className="text-[20px] font-semibold tracking-tight text-text-1">设置</h2>
      </div>

      {/* Model & Engine */}
      <section className="card divide-y divide-border">
        <div className="flex items-center justify-between px-5 py-4">
          <div className="flex items-center gap-3">
            <Cpu className="h-4 w-4 text-accent" strokeWidth={1.75} />
            <div>
              <div className="text-[13.5px] font-medium text-text-1">{health.model}</div>
              <div className="text-[12px] text-text-3">{health.engine}</div>
            </div>
          </div>
          <div className="text-right text-[12px] text-text-2 tabular-nums">
            <div>最近一轮文字对话</div>
            <div className="text-text-3">{ttft ? '首字 ' + ttft + 'ms · 总计 ' + total + 'ms' : '暂无耗时记录'}</div>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5 text-[13px]">
          <span className="text-text-2">勿扰时段</span>
          <div className="flex items-center gap-2">
            <input
              type="time"
              value={prefs.dndStart}
              onChange={(e) => updatePrefs({ dndStart: e.target.value })}
              className="rounded-md border border-border bg-bg px-2 py-1 font-mono text-[12px] text-text-1 tabular-nums focus:border-primary/60 focus:outline-none"
            />
            <span className="text-text-3">–</span>
            <input
              type="time"
              value={prefs.dndEnd}
              onChange={(e) => updatePrefs({ dndEnd: e.target.value })}
              className="rounded-md border border-border bg-bg px-2 py-1 font-mono text-[12px] text-text-1 tabular-nums focus:border-primary/60 focus:outline-none"
            />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-[13px]">
          <div>
            <label className="flex items-center gap-2 text-text-1">
              <input type="checkbox" className="accent-[#6C5CE7]" checked={prefs.proactiveEnabled !== false}
                onChange={e=>updatePrefs({proactiveEnabled:e.target.checked})}/>
              主动对话
            </label>
            <p className="mt-1 text-xs text-text-3">在前台会话或通话中主动聊一句，等你回应后才会再次发起。遵守勿扰时段。</p>
          </div>
          <select className="rounded-md border border-border bg-bg px-2 py-1 text-text-1" aria-label="主动对话等待时间"
            disabled={prefs.proactiveEnabled===false} value={prefs.proactiveSeconds ?? 90}
            onChange={e=>updatePrefs({proactiveSeconds:Number(e.target.value)})}>
            {[15,30,60,90,180,300].map(n=><option key={n} value={n}>空闲 {n} 秒</option>)}
          </select>
        </div>
        <div className="flex items-center justify-between gap-2 px-5 py-3.5 text-[13px]">
          <span className="inline-flex items-center gap-2 text-text-2">
            <Bell className="h-3.5 w-3.5 text-text-3" strokeWidth={1.75} />
            切出浏览器时的系统通知
          </span>
          <button
            type="button"
            onClick={async () => {
              if (!('Notification' in window)) {
                pushToast({ message: '当前浏览器不支持系统通知', variant: 'warn' })
                return
              }
              const perm = await Notification.requestPermission()
              setNotifPerm(perm)
              pushToast({
                message: perm === 'granted' ? '已开启系统通知' : '未开启系统通知',
                variant: perm === 'granted' ? 'success' : 'warn',
              })
            }}
            className="rounded-md border border-border bg-bg px-2.5 py-1 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
          >
            {notifPerm === 'granted' ? '已授权' : '授权通知'}
          </button>
        </div>
      </section>

      {/* Real-time multimodal permissions & streaming panel */}
      <PerceptionPanel />

      {/* 4 Built-in Skins per design doc §1.3 */}
      <section className="card p-5">
        <div className="mb-3 flex items-center gap-2 text-[13.5px] font-medium text-text-1">
          <Palette className="h-4 w-4 text-primary" strokeWidth={1.75} />
          内置配色（深色主题 · 4 套）
        </div>
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          {SKINS.map((s) => {
            const active = skin === s.id
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => {
                  setSkin(s.id)
                  pushToast({ message: `已切换配色：${s.name}` })
                }}
                className={cn(
                  'flex flex-col items-start gap-2 rounded-[10px] border p-3 transition-colors',
                  active
                    ? 'border-primary/60 bg-surface-2'
                    : 'border-border bg-bg/60 hover:border-border-strong',
                )}
              >
                <div className="flex items-center gap-1.5">
                  <span className="h-3.5 w-3.5 rounded-full" style={{ backgroundColor: s.primary }} />
                  <span className="h-3.5 w-3.5 rounded-full" style={{ backgroundColor: s.accent }} />
                </div>
                <span className="text-[12.5px] font-medium text-text-1">{s.name}</span>
              </button>
            )
          })}
        </div>
      </section>

      {/* Shortcuts */}
      <section className="card p-5">
        <div className="mb-3 flex items-center gap-2 text-[13.5px] font-medium text-text-1">
          <Keyboard className="h-4 w-4 text-text-3" strokeWidth={1.75} />
          快捷键
        </div>
        <div className="grid gap-2 text-[12.5px] sm:grid-cols-2">
          {[
            { label: '命令面板', key: '⌘ / Ctrl + K' },
            { label: '中断当前输出', key: 'Esc' },
            { label: '发送消息', key: '⌘ / Ctrl + Enter' },
            { label: '简历筛选左右滑', key: '← / →' },
          ].map((row) => (
            <div
              key={row.label}
              className="flex items-center justify-between rounded-lg border border-border bg-bg/50 px-3 py-2"
            >
              <span className="text-text-2">{row.label}</span>
              <kbd className="rounded border border-border-strong bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-text-1">
                {row.key}
              </kbd>
            </div>
          ))}
        </div>
      </section>

      {/* Logs & Reset */}
      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <button
          type="button"
          onClick={handleExportLogs}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3.5 py-2 text-[12.5px] text-text-2 hover:border-border-strong hover:text-text-1"
        >
          <Download className="h-3.5 w-3.5" strokeWidth={1.75} />
          导出日志
        </button>

        <button
          type="button"
          onClick={resetToOnboarding}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3.5 py-2 text-[12.5px] text-text-2 hover:border-warn/40 hover:text-warn"
        >
          <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} />
          恢复初始并重新入职
        </button>
      </div>
    </div>
  )
}
