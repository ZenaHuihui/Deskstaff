import { useEffect, useState } from 'react'
import { Check, RotateCcw, UserMinus } from 'lucide-react'
import type { PersonaTraitsVector } from '../types'
import { useAppStore } from '../stores/appStore'
import { getPersonaById } from '../data/resumes'
import { Portrait } from '../components/shared/Portrait'
import { ConfirmModal } from '../components/shared/ConfirmModal'
import { cn } from '../lib/utils'

const TRAIT_META: Array<{ key: keyof PersonaTraitsVector; label: string; low: string; high: string }> = [
  { key: 'openness', label: '开放性', low: '务实稳健', high: '发散探索' },
  { key: 'conscientiousness', label: '尽责性', low: '松弛灵活', high: '严谨周全' },
  { key: 'extraversion', label: '外向性', low: '安静克制', high: '主动健谈' },
  { key: 'agreeableness', label: '宜人性', low: '直率犀利', high: '温和配合' },
  { key: 'emotionalStability', label: '情绪稳定性', low: '感性共情', high: '冷静沉着' },
]

export function PersonalityPage() {
  const profile = useAppStore(s => s.profile)
  const setAdaptation = useAppStore(s => s.setAdaptation)
  const hired = useAppStore((s) => s.hiredPersona)
  const setToneMode = useAppStore((s) => s.setToneMode)
  const updateHiredTraits = useAppStore((s) => s.updateHiredTraits)
  const resetToOnboarding = useAppStore((s) => s.resetToOnboarding)
  const pushToast = useAppStore((s) => s.pushToast)

  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<PersonaTraitsVector | null>(hired ? { ...hired.traits } : null)
  const [fireConfirmOpen, setFireConfirmOpen] = useState(false)

  useEffect(() => {
    if (hired && !editing) setDraft({ ...hired.traits })
  }, [hired, editing])

  if (!hired || !draft) return null

  const baseTraits = getPersonaById(hired.id)?.traits || hired.traits
  const hasChanged = TRAIT_META.some((t) => draft[t.key] !== hired.traits[t.key])

  const saveTraits = async () => {
    if (!await updateHiredTraits(draft)) return
    setEditing(false)
    pushToast({ message: '人格已保存，通话中的生效状态以推理回执为准', variant: 'success' })
  }

  const resetDefaults = async () => {
    setDraft({ ...baseTraits })
    if (!await updateHiredTraits({ ...baseTraits })) return
    setEditing(false)
    setToneMode('default')
    pushToast({ message: '已恢复初始性格' })
  }

  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5 py-2">
      {/* Active staff header card (no weakness / quirk shown) */}
      <section className="card flex flex-wrap items-center justify-between gap-4 p-5">
        <div className="flex min-w-0 items-center gap-4">
          <Portrait
            id={hired.id}
            bg={hired.avatarBg}
            className="h-[68px] w-[58px] rounded-lg border border-border-strong"
          />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[19px] font-semibold text-text-1">{hired.name}</h2>
              <span className="rounded-full border border-border-strong bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-text-2">
                {hired.mbti}
              </span>
              <span className="text-[12.5px] text-text-3">{hired.personalityType}</span>
            </div>
            <p className="mt-1 truncate text-[13px] text-text-2">{hired.catchphrase}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {hired.specialties.map((s) => (
                <span
                  key={s}
                  className="rounded-full border border-border bg-bg px-2 py-0.5 text-[11px] text-text-2"
                >
                  {s}
                </span>
              ))}
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setFireConfirmOpen(true)}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-warn/35 bg-warn-soft px-3.5 py-2 text-[12.5px] font-medium text-warn transition-colors hover:bg-warn/20"
        >
          <UserMinus className="h-3.5 w-3.5" strokeWidth={1.75} />
          炒了他
        </button>
      </section>

      {/* Big Five (OCEAN) interactive tuning sliders */}
      <section className="card p-5">
        <div className="mb-4 flex items-center justify-between gap-2">
          <h3 className="text-[14px] font-semibold text-text-1">人格特征向量</h3>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={resetDefaults}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
            >
              <RotateCcw className="h-3 w-3" strokeWidth={1.75} />
              恢复初始
            </button>
            <button
              type="button"
              disabled={!hasChanged}
              onClick={saveTraits}
              className="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-1 text-[12px] font-medium text-white transition-colors hover:bg-[#7b6cf0] disabled:opacity-40"
            >
              <Check className="h-3 w-3" strokeWidth={2.2} />
              保存
            </button>
          </div>
        </div>

        <div className="space-y-4">
          {TRAIT_META.map((item) => {
            const val = draft[item.key]
            const delta = val - (profile?.baseline || baseTraits)[item.key]
            return (
              <div key={item.key} className="space-y-1.5">
                <div className="flex items-center justify-between text-[13px]">
                  <span className="font-medium text-text-1">{item.label}</span>
                  <div className="flex items-center gap-2 tabular-nums">
                    <span className="text-[11px] text-text-3">
                      {item.low} — {item.high}
                    </span>
                    <span className="w-8 text-right font-semibold text-text-1">{val}</span>
                    {delta !== 0 && (
                      <span
                        className={cn(
                          'w-9 text-right text-[11px] font-medium',
                          delta > 0 ? 'text-accent' : 'text-warn',
                        )}
                      >
                        {delta > 0 ? `+${delta}` : delta}
                      </span>
                    )}
                  </div>
                </div>
                <input
                  type="range"
                  aria-label={item.label}
                  min={0}
                  max={100}
                  value={val}
                  onChange={(e) => {
                    const next = Number(e.target.value)
                    setEditing(true)
                    setDraft(prev => prev ? { ...prev, [item.key]: next } : prev)
                  }}
                  className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-white/[0.08] accent-[#6C5CE7]"
                />
              </div>
            )
          })}
        </div>
      </section>

      {profile && (
        <section className="card space-y-4 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-[14px] font-semibold text-text-1">人格演化与通话记忆</h3>
            <div className="flex flex-wrap gap-3">
              {(['learning','call_memory'] as const).map(key => (
                <label key={key} className="flex cursor-pointer items-center gap-2 text-[13px] text-text-2">
                  <input type="checkbox" checked={profile[key]} className="accent-[#6C5CE7]"
                    onChange={e => setAdaptation(key,e.target.checked)} />
                  {key === 'learning' ? '自动演化' : '通话长期记忆'}
                </label>
              ))}
            </div>
          </div>
          <p className="text-[12px] leading-5 text-text-2">
            对话中的偏好和重复操作会调整五维向量。手动保存会重设基准，滑杆旁显示相对基准的变化，每维最多自动偏移 15 分。
            通话中任一开关开启时，Mac 会在本地转写你的声音，不保存录音。记忆可在记忆页管理。
          </p>
          {profile.changes.length === 0 && <p className="text-[12px] text-text-3">尚无自动调整记录</p>}
          {profile.changes.map((change, i) => (
            <div key={i} className="flex flex-wrap justify-between gap-2 border-t border-border pt-3 text-[12px]">
              <span className="text-text-2">{change.time.replace('T',' ').slice(5,16)} · {
                ({voice:'语音偏好', supplement:'通话补充', chat:'文字偏好', interrupt:'多次打断', complete:'完成任务'} as Record<string,string>)[change.kind]
              }</span>
              <span className="text-accent">{TRAIT_META.filter(t => change.delta[t.key]).map(t => {
                const delta = change.delta[t.key]!
                return t.label + (delta > 0 ? ' +' : ' ') + delta
              }).join(' · ')}</span>
            </div>
          ))}
        </section>
      )}

      <ConfirmModal
        open={fireConfirmOpen}
        title={`炒掉「${hired.name}」？`}
        description="确认后将返回招聘面试流程重新挑选。"
        confirmText="确认解雇"
        onConfirm={() => {
          setFireConfirmOpen(false)
          resetToOnboarding()
        }}
        onCancel={() => setFireConfirmOpen(false)}
      />
    </div>
  )
}
