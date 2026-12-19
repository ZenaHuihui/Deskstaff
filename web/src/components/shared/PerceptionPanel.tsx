import { useEffect } from 'react'
import {
  Camera,
  ExternalLink,
  Mic,
  Monitor,
  MousePointerClick,
  Pause,
  Play,
  Radio,
  RefreshCw,
  Wifi,
  WifiOff,
} from 'lucide-react'
import type { OsPermissionChannel, OsPermissionStatus } from '../../types'
import { usePerceptionStore, type ChannelStatus } from '../../stores/perceptionStore'
import { perceptionManager } from '../../lib/perception'
import { useAppStore } from '../../stores/appStore'
import { cn } from '../../lib/utils'

function formatKb(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function browserStatusBadge(ch: ChannelStatus) {
  if (ch.active) {
    return { text: '实时传输中', cls: 'border-accent/35 bg-accent-soft text-accent' }
  }
  if (ch.permission === 'requesting') {
    return { text: '等待授权', cls: 'border-primary/40 bg-primary-soft text-[#b4a9ff]' }
  }
  if (ch.permission === 'denied' || ch.permission === 'error') {
    return { text: '未授权', cls: 'border-warn/35 bg-warn-soft text-warn' }
  }
  return { text: '未开启', cls: 'border-border bg-white/[0.04] text-text-3' }
}

function osStatusBadge(status: OsPermissionStatus, connected: boolean) {
  if (!connected) {
    return { text: '后端未连', cls: 'border-border bg-white/[0.04] text-text-3' }
  }
  if (status === 'granted') {
    return { text: '系统已授权', cls: 'border-accent/35 bg-accent-soft text-accent' }
  }
  if (status === 'denied') {
    return { text: '系统未授权', cls: 'border-warn/35 bg-warn-soft text-warn' }
  }
  if (status === 'not_determined') {
    return { text: '待首次申请', cls: 'border-primary/40 bg-primary-soft text-[#b4a9ff]' }
  }
  return { text: '未知', cls: 'border-border bg-white/[0.04] text-text-3' }
}

const OS_CHANNELS: Array<{
  key: OsPermissionChannel
  title: string
  desc: string
  icon: typeof Monitor
}> = [
  { key: 'screen', title: '屏幕录制', desc: '仅检查系统屏幕权限，推理请使用浏览器采集', icon: Monitor },
  { key: 'camera', title: '摄像头', desc: '仅检查系统相机权限', icon: Camera },
  { key: 'mic', title: '麦克风', desc: '仅检查系统麦克风权限', icon: Mic },
  { key: 'accessibility', title: '辅助功能', desc: '读取活动窗口标题与光标上下文', icon: MousePointerClick },
]

export function PerceptionPanel() {
  const sourceMode = usePerceptionStore((s) => s.sourceMode)
  const setSourceMode = usePerceptionStore((s) => s.setSourceMode)
  const backendConnected = usePerceptionStore((s) => s.backendConnected)
  const backendPlatform = usePerceptionStore((s) => s.backendPlatform)
  const backendLoading = usePerceptionStore((s) => s.backendLoading)
  const backendPermissions = usePerceptionStore((s) => s.backendPermissions)
  const refreshBackendPermissions = usePerceptionStore((s) => s.refreshBackendPermissions)
  const toggleBackendPermission = usePerceptionStore((s) => s.toggleBackendPermission)
  const openBackendSettings = usePerceptionStore((s) => s.openBackendSettings)

  const wsUrl = usePerceptionStore((s) => s.wsUrl)
  const setWsUrl = usePerceptionStore((s) => s.setWsUrl)
  const wsConnected = usePerceptionStore((s) => s.wsConnected)
  const camera = usePerceptionStore((s) => s.camera)
  const screen = usePerceptionStore((s) => s.screen)
  const mic = usePerceptionStore((s) => s.mic)
  const intervalMs = usePerceptionStore((s) => s.intervalMs)
  const pausedAll = usePerceptionStore((s) => s.pausedAll)
  const setPausedAll = usePerceptionStore((s) => s.setPausedAll)
  const pushToast = useAppStore((s) => s.pushToast)

  useEffect(() => {
    if (sourceMode === 'backend') refreshBackendPermissions()
  }, [sourceMode, refreshBackendPermissions])

  const anyBrowserActive = camera.active || screen.active || mic.active

  const browserChannels = [
    {
      key: 'camera' as const,
      title: '摄像头',
      desc: `预览每秒 ${(1000 / intervalMs).toFixed(intervalMs === 1000 ? 0 : 1)} 帧 · 640px JPEG`,
      icon: Camera,
      data: camera,
      enable: () => perceptionManager.enableCamera(),
      disable: () => perceptionManager.disableCamera(),
    },
    {
      key: 'screen' as const,
      title: '桌面截图',
      desc: `预览每秒 ${(1000 / intervalMs).toFixed(intervalMs === 1000 ? 0 : 1)} 帧 · 1280px JPEG`,
      icon: Monitor,
      data: screen,
      enable: () => perceptionManager.enableScreen(),
      disable: () => perceptionManager.disableScreen(),
    },
    {
      key: 'mic' as const,
      title: '麦克风音频',
      desc: '实时 PCM16 · 16kHz 流式',
      icon: Mic,
      data: mic,
      enable: () => perceptionManager.enableMic(),
      disable: () => perceptionManager.disableMic(),
    },
  ]

  return (
    <section className="card overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <Radio className="h-4 w-4 text-accent" strokeWidth={1.75} />
          <div>
            <div className="text-[13.5px] font-medium text-text-1">
              系统权限与感知
            </div>
          </div>
        </div>

        {/* Mode segmented switch */}
        <div className="inline-flex rounded-lg border border-border bg-bg p-0.5 text-[12px]">
          <button
            type="button"
            onClick={() => setSourceMode('backend')}
            className={cn(
              'rounded-md px-2.5 py-1 font-medium transition-colors',
              sourceMode === 'backend'
                ? 'bg-surface-2 text-text-1'
                : 'text-text-3 hover:text-text-1',
            )}
          >
            桌面权限桥
          </button>
          <button
            type="button"
            onClick={() => setSourceMode('browser')}
            className={cn(
              'rounded-md px-2.5 py-1 font-medium transition-colors',
              sourceMode === 'browser'
                ? 'bg-surface-2 text-text-1'
                : 'text-text-3 hover:text-text-1',
            )}
          >
            浏览器采集
          </button>
        </div>
      </div>

      {/* Mode 1: Backend OS Permission Console */}
      {sourceMode === 'backend' ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-bg/45 px-5 py-2.5 text-[12px]">
            <div className="flex items-center gap-2">
              <span
                className={cn(
                  'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium',
                  backendConnected
                    ? 'border-accent/35 bg-accent-soft text-accent'
                    : 'border-border bg-surface text-text-3',
                )}
              >
                {backendConnected ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />}
                {backendConnected
                  ? `已连接后端 (${backendPlatform || 'local'})`
                  : '未检测到本地桥接服务 (127.0.0.1:8000)'}
              </span>
            </div>
            <button
              type="button"
              onClick={async () => {
                const ok = await refreshBackendPermissions()
                pushToast({
                  message: ok ? '已刷新系统 OS 权限状态' : '未连上 /api/permissions，请先启动桥接脚本',
                  variant: ok ? 'success' : 'warn',
                })
              }}
              className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11.5px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
            >
              <RefreshCw className={cn('h-3 w-3', backendLoading && 'animate-spin')} />
              刷新状态
            </button>
          </div>

          {!backendConnected && (
            <div className="border-b border-border bg-primary-soft/35 px-5 py-3 text-[12px] text-text-2">
              在终端启动零依赖权限桥接脚本即可联调：
              <code className="ml-1.5 rounded border border-border-strong bg-bg px-2 py-0.5 font-mono text-[11.5px] text-accent">
                python3 desktop/os_permissions.py --serve
              </code>
            </div>
          )}

          <div className="divide-y divide-border">
            {OS_CHANNELS.map((ch) => {
              const Icon = ch.icon
              const entry = backendPermissions[ch.key]
              const badge = osStatusBadge(entry.status, backendConnected)
              const isOn = entry.enabled

              return (
                <div
                  key={ch.key}
                  className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="flex min-w-0 items-center gap-3.5">
                    <div
                      className={cn(
                        'flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border',
                        entry.active
                          ? 'border-accent/40 bg-accent-soft text-accent'
                          : 'border-border bg-bg text-text-3',
                      )}
                    >
                      <Icon className="h-[18px] w-[18px]" strokeWidth={1.65} />
                    </div>
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13.5px] font-medium text-text-1">{ch.title}</span>
                        <span className={cn('rounded-full border px-2 py-0.5 text-[10.5px] font-medium', badge.cls)}>
                          {badge.text}
                        </span>
                        {entry.active && (
                          <span className="rounded-full border border-accent/30 bg-accent-soft px-2 py-0.5 text-[10.5px] text-accent">
                            采集中
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[12px] text-text-3">{ch.desc}</div>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    {backendConnected && entry.status !== 'granted' && (
                      <button
                        type="button"
                        onClick={async () => {
                          await openBackendSettings(ch.key)
                          pushToast({ message: `已请求打开「${ch.title}」系统设置` })
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-border bg-surface-2 px-2.5 py-1.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
                      >
                        <ExternalLink className="h-3 w-3" />
                        去设置
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={!backendConnected || backendLoading}
                      onClick={async () => {
                        await toggleBackendPermission(ch.key, !isOn)
                      }}
                      className={cn(
                        'relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-40',
                        isOn ? 'bg-accent' : 'bg-white/[0.12]',
                      )}
                      title={isOn ? '关闭权限桥开关' : '开启权限桥开关'}
                    >
                      <span
                        className={cn(
                          'absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform',
                          isOn ? 'translate-x-4' : 'translate-x-0.5',
                        )}
                      />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      ) : (
        /* Mode 2: Browser Fallback Capture */
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-bg/45 px-5 py-2.5 text-[12px]">
            <span
              className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium',
                wsConnected
                  ? 'border-accent/35 bg-accent-soft text-accent'
                  : 'border-border bg-surface text-text-3',
              )}
            >
              {wsConnected ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />}
              {wsConnected ? 'WS 已连后端' : '通话未开启 · 画面随消息发送'}
            </span>

            {anyBrowserActive && (
              <button
                type="button"
                onClick={() => {
                  perceptionManager.clearAudioBuffer()
                  setPausedAll(!pausedAll)
                  pushToast({
                    message: pausedAll ? '已恢复浏览器感知传输' : '已暂停发送（保留授权）',
                  })
                }}
                className={cn(
                  'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-colors',
                  pausedAll
                    ? 'border-accent/35 bg-accent-soft text-accent'
                    : 'border-border bg-surface-2 text-text-2 hover:text-text-1',
                )}
              >
                {pausedAll ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
                {pausedAll ? '恢复' : '暂停'}
              </button>
            )}
          </div>

          <div className="divide-y divide-border">
            {browserChannels.map((ch) => {
              const Icon = ch.icon
              const badge = ch.data.active && !wsConnected ? {text:'本地预览',cls:'text-text-2'} : browserStatusBadge(ch.data)
              return (
                <div
                  key={ch.key}
                  className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="flex min-w-0 items-center gap-3.5">
                    {ch.key !== 'mic' && ch.data.previewUrl ? (
                      <img
                        src={ch.data.previewUrl}
                        alt={`${ch.title}实时预览`}
                        className="h-12 w-20 shrink-0 rounded-md border border-border-strong bg-bg object-cover"
                      />
                    ) : (
                      <div
                        className={cn(
                          'flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border',
                          ch.data.active
                            ? 'border-accent/40 bg-accent-soft text-accent'
                            : 'border-border bg-bg text-text-3',
                        )}
                      >
                        <Icon className="h-[18px] w-[18px]" strokeWidth={1.65} />
                      </div>
                    )}

                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13.5px] font-medium text-text-1">{ch.title}</span>
                        <span className={cn('rounded-full border px-2 py-0.5 text-[10.5px] font-medium', badge.cls)}>
                          {pausedAll && ch.data.active ? '已暂停' : badge.text}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[12px] text-text-3 tabular-nums">
                        {ch.desc}
                        {ch.data.framesSent > 0 && (
                          <>
                            {' · '}{ch.key === 'mic' ? '已发' : '模型已处理'} {ch.data.framesSent} {ch.key === 'mic' ? '块' : '帧'}{ch.key === 'mic' && '（' + formatKb(ch.data.bytesSent) + '）'}
                          </>
                        )}
                      </div>
                      {ch.data.lastError && (
                        <div className="mt-1 text-[11.5px] text-warn">{ch.data.lastError}</div>
                      )}
                      {ch.key === 'mic' && ch.data.active && (
                        <div className="mt-2 flex h-1.5 w-[180px] overflow-hidden rounded-full bg-white/[0.08]">
                          <div
                            className="h-full rounded-full bg-accent transition-[width] duration-75"
                            style={{ width: `${Math.round(mic.level * 100)}%` }}
                          />
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    {ch.data.active ? (
                      <button
                        type="button"
                        onClick={ch.disable}
                        className="rounded-lg border border-warn/35 bg-warn-soft px-3 py-1.5 text-[12.5px] font-medium text-warn"
                      >
                        停止
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={async () => {
                          const ok = await ch.enable()
                          if (ok) pushToast({ message: `已开启浏览器${ch.title}采集`, variant: 'success' })
                        }}
                        className="rounded-lg bg-primary px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#7b6cf0]"
                      >
                        授权并开启
                      </button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          <div className="flex flex-col gap-3 border-t border-border bg-bg/50 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-1 items-center gap-2">
              <span className="shrink-0 text-[11.5px] text-text-3">上行 WS</span>
              <input
                value={wsUrl}
                onChange={(e) => setWsUrl(e.target.value)}
                className="w-full max-w-[300px] rounded-lg border border-border bg-surface px-2.5 py-1 font-mono text-[11.5px] text-text-1 focus:border-primary/60 focus:outline-none"
              />
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-[11.5px] text-text-3">采样</span>
              {[1000, 2000, 3000].map((ms) => (
                <button
                  key={ms}
                  type="button"
                  onClick={() => perceptionManager.updateInterval(ms)}
                  className={cn(
                    'rounded-md border px-2 py-0.5 font-mono text-[11px] tabular-nums',
                    intervalMs === ms
                      ? 'border-primary/50 bg-primary-soft text-text-1'
                      : 'border-border bg-surface text-text-3',
                  )}
                >
                  {ms / 1000}s
                </button>
              ))}
            </div>
          </div>
        </>
      )}

    </section>
  )
}
