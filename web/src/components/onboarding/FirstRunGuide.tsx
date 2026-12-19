import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  ArrowRight,
  Camera,
  Check,
  ExternalLink,
  Mic,
  Monitor,
  Moon,
  MousePointerClick,
  PanelLeft,
  PanelRight,
  RefreshCw,
} from 'lucide-react'
import type { FirstRunPrefs, OsPermissionChannel } from '../../types'
import { useAppStore } from '../../stores/appStore'
import { usePerceptionStore } from '../../stores/perceptionStore'
import { Portrait } from '../shared/Portrait'
import { cn } from '../../lib/utils'

interface FirstRunGuideProps {
  onComplete: (prefs: FirstRunPrefs) => void
}

const OS_PERM_ITEMS: Array<{
  key: OsPermissionChannel
  label: string
  icon: typeof Monitor
}> = [
  { key: 'screen', label: '屏幕录制', icon: Monitor },
  { key: 'camera', label: '摄像头', icon: Camera },
  { key: 'mic', label: '麦克风', icon: Mic },
  { key: 'accessibility', label: '辅助功能', icon: MousePointerClick },
]

export function FirstRunGuide({ onComplete }: FirstRunGuideProps) {
  const persona = useAppStore((s) => s.hiredPersona)
  const initialPrefs = useAppStore((s) => s.prefs)
  const pushToast = useAppStore((s) => s.pushToast)

  const backendConnected = usePerceptionStore((s) => s.backendConnected)
  const backendLoading = usePerceptionStore((s) => s.backendLoading)
  const backendPermissions = usePerceptionStore((s) => s.backendPermissions)
  const refreshBackendPermissions = usePerceptionStore((s) => s.refreshBackendPermissions)
  const toggleBackendPermission = usePerceptionStore((s) => s.toggleBackendPermission)
  const openBackendSettings = usePerceptionStore((s) => s.openBackendSettings)

  const [callName, setCallName] = useState(initialPrefs.callName === '你' ? '' : initialPrefs.callName)
  const [dndStart, setDndStart] = useState(initialPrefs.dndStart)
  const [dndEnd, setDndEnd] = useState(initialPrefs.dndEnd)
  const [petEdge, setPetEdge] = useState<'right' | 'left'>(initialPrefs.petEdge)

  useEffect(() => {
    refreshBackendPermissions()
  }, [refreshBackendPermissions])

  if (!persona) return null

  return (
    <div className="flex flex-1 items-center justify-center px-6 py-10">
      <motion.div
        initial={{ opacity: 0, y: 16, scale: 0.985 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.28, ease: [0.2, 0.8, 0.2, 1] }}
        className="w-full max-w-[590px] rounded-[12px] border border-border-strong bg-surface p-8"
      >
        <div className="flex items-center gap-3.5 border-b border-border pb-5">
          <Portrait
            id={persona.id}
            bg={persona.avatarBg}
            className="h-14 w-12 rounded-lg border border-border-strong"
          />
          <div>
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1 rounded-full border border-accent/35 bg-accent-soft px-2 py-0.5 text-[10.5px] font-medium text-accent">
                <Check className="h-3 w-3" strokeWidth={2.2} />
                已录用
              </span>
              <span className="text-[11px] text-text-3">入职前 10 秒设置</span>
            </div>
            <h2 className="mt-1 text-[19px] font-semibold text-text-1">
              {persona.name} · {persona.mbti} · {persona.personalityType}
            </h2>
          </div>
        </div>

        {/* Big Five (OCEAN) Persona traits vector confirmation */}
        <div className="mt-5 rounded-lg border border-border bg-bg p-3.5">
          <div className="mb-2.5 flex items-center justify-between text-[11.5px]">
            <span className="font-medium text-text-2">人格特征向量</span>
          </div>
          <div className="grid grid-cols-5 gap-2">
            {[
              { k: '开放性', v: persona.traits.openness },
              { k: '尽责性', v: persona.traits.conscientiousness },
              { k: '外向性', v: persona.traits.extraversion },
              { k: '宜人性', v: persona.traits.agreeableness },
              { k: '情绪稳定', v: persona.traits.emotionalStability },
            ].map((item) => (
              <div key={item.k} className="text-center">
                <div className="text-[11px] text-text-3">{item.k}</div>
                <div className="mt-0.5 text-[14px] font-semibold text-text-1 tabular-nums">
                  {item.v}
                </div>
                <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
                  <div className="h-full rounded-full bg-primary" style={{ width: `${item.v}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="mt-6 space-y-5">
          <div>
            <label htmlFor="pref-callname" className="mb-1.5 block text-[12.5px] font-medium text-text-2">
              希望 {persona.name} 怎么称呼你
            </label>
            <input
              id="pref-callname"
              value={callName}
              onChange={(e) => setCallName(e.target.value)}
              placeholder="例如：阿辉 / 老板 / 直接叫我你"
              className="w-full rounded-[12px] border border-border bg-bg px-3.5 py-2.5 text-[13.5px] text-text-1 placeholder:text-text-3 focus:border-primary/70 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <div className="mb-1.5 flex items-center gap-1.5 text-[12.5px] font-medium text-text-2">
                <Moon className="h-3.5 w-3.5 text-text-3" strokeWidth={1.75} />
                勿扰开始
              </div>
              <input
                type="time"
                value={dndStart}
                onChange={(e) => setDndStart(e.target.value)}
                className="w-full rounded-[12px] border border-border bg-bg px-3 py-2 text-[13px] text-text-1 tabular-nums focus:border-primary/70 focus:outline-none"
              />
            </div>
            <div>
              <div className="mb-1.5 text-[12.5px] font-medium text-text-2">勿扰结束</div>
              <input
                type="time"
                value={dndEnd}
                onChange={(e) => setDndEnd(e.target.value)}
                className="w-full rounded-[12px] border border-border bg-bg px-3 py-2 text-[13px] text-text-1 tabular-nums focus:border-primary/70 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <div className="mb-2 text-[12.5px] font-medium text-text-2">桌面挂件默认位置</div>
            <div className="grid grid-cols-2 gap-2.5">
              {[
                { val: 'right' as const, label: '屏幕右下角（推荐）', icon: PanelRight },
                { val: 'left' as const, label: '屏幕左下角', icon: PanelLeft },
              ].map((opt) => {
                const Icon = opt.icon
                const active = petEdge === opt.val
                return (
                  <button
                    key={opt.val}
                    type="button"
                    onClick={() => setPetEdge(opt.val)}
                    className={cn(
                      'flex items-center justify-center gap-2 rounded-[12px] border py-2.5 text-[13px] transition-colors',
                      active
                        ? 'border-primary/55 bg-primary-soft text-text-1 font-medium'
                        : 'border-border bg-bg text-text-2 hover:border-border-strong hover:text-text-1',
                    )}
                  >
                    <Icon className="h-4 w-4" strokeWidth={1.75} />
                    <span>{opt.label}</span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* OS-level Backend Permissions (consistent with Settings -> PerceptionPanel) */}
          <div>
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="text-[12.5px] font-medium text-text-2">系统权限</span>
              <button
                type="button"
                onClick={async () => {
                  const ok = await refreshBackendPermissions()
                  pushToast({
                    message: ok ? '已刷新系统权限状态' : '未检测到本地桥接服务 (127.0.0.1:8000)',
                    variant: ok ? 'success' : 'warn',
                  })
                }}
                className="inline-flex items-center gap-1 text-[11px] text-text-3 transition-colors hover:text-text-1"
              >
                <RefreshCw className={cn('h-3 w-3', backendLoading && 'animate-spin')} />
                {backendConnected ? '刷新' : '重连后端'}
              </button>
            </div>

            {!backendConnected && (
              <div className="mb-2 rounded-lg border border-border bg-bg/70 px-3 py-2 text-[11.5px] text-text-3">
                未检测到本地权限服务。可先运行{' '}
                <code className="font-mono text-accent">python3 desktop/os_permissions.py --serve</code>{' '}
                后刷新，或直接跳过稍后配置。
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              {OS_PERM_ITEMS.map((item) => {
                const Icon = item.icon
                const entry = backendPermissions[item.key]
                const granted = backendConnected && entry.status === 'granted'
                const enabled = backendConnected && entry.enabled

                return (
                  <div
                    key={item.key}
                    className={cn(
                      'flex items-center justify-between gap-2 rounded-[10px] border px-3 py-2 transition-colors',
                      granted
                        ? 'border-accent/40 bg-accent-soft/70'
                        : 'border-border bg-bg',
                    )}
                  >
                    <button
                      type="button"
                      disabled={!backendConnected || backendLoading}
                      onClick={async () => {
                        await toggleBackendPermission(item.key, granted ? !enabled : true)
                      }}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left disabled:opacity-60"
                    >
                      <Icon
                        className={cn('h-3.5 w-3.5 shrink-0', granted ? 'text-accent' : 'text-text-3')}
                        strokeWidth={1.75}
                      />
                      <div className="min-w-0">
                        <div className="truncate text-[12.5px] font-medium text-text-1">
                          {item.label}
                        </div>
                        <div className={cn('text-[10.5px]', granted ? 'text-accent' : 'text-text-3')}>
                          {!backendConnected
                            ? '待连接后端'
                            : granted
                              ? enabled
                                ? '已授权 · 已开启'
                                : '系统已授权'
                              : entry.status === 'not_determined'
                                ? '待首次授权'
                                : '未授权'}
                        </div>
                      </div>
                    </button>

                    {backendConnected && !granted && (
                      <button
                        type="button"
                        onClick={() => openBackendSettings(item.key)}
                        title="打开系统隐私设置"
                        className="rounded p-1 text-text-3 transition-colors hover:bg-surface-2 hover:text-text-1"
                      >
                        <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.75} />
                      </button>
                    )}
                  </div>
                )
              })}
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={() =>
            onComplete({
              callName: callName.trim() || '你',
              dndStart,
              dndEnd,
              petEdge,
            })
          }
          className="group mt-8 inline-flex h-11 w-full items-center justify-center gap-2 rounded-[12px] bg-primary text-[14px] font-medium text-white transition-colors hover:bg-[#7b6cf0]"
        >
          <span>启动桌面挂件与工作台</span>
          <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" strokeWidth={1.85} />
        </button>
      </motion.div>
    </div>
  )
}
