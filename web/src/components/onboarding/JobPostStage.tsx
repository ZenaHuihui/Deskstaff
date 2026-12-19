import { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowLeft, ArrowRight, Radio } from 'lucide-react'
import { useAppStore } from '../../stores/appStore'
import { PERSONA_RESUMES } from '../../data/resumes'
import { soundFX } from '../../lib/sound'
import { cn } from '../../lib/utils'

const STYLE_OPTIONS = ['严谨高效', '幽默松弛', '高压督促', '温柔细致', '极客自动化']
const NEED_OPTIONS = [
  '日程与待办统筹',
  '深度工作与节奏看护',
  '文档起草与信息整理',
  '子任务拆分与工具协同',
  '桌面状态主动协助',
  '按需即时调整沟通风格',
]

interface JobPostStageProps {
  onBack: () => void
  onBroadcastDone: () => void
}

export function JobPostStage({ onBack, onBroadcastDone }: JobPostStageProps) {
  const brief = useAppStore((s) => s.brief)
  const setBrief = useAppStore((s) => s.setBrief)

  const [broadcasting, setBroadcasting] = useState(false)
  const [receivedCount, setReceivedCount] = useState(0)
  const [feed, setFeed] = useState<string[]>([])

  const toggleItem = (list: string[], val: string) =>
    list.includes(val) ? list.filter((x) => x !== val) : [...list, val]

  const startBroadcast = async () => {
    setBroadcasting(true)
    setReceivedCount(0)
    setFeed([])
    soundFX.playBroadcast()
    await new Promise((r) => setTimeout(r, 380))

    for (let i = 0; i < PERSONA_RESUMES.length; i++) {
      const p = PERSONA_RESUMES[i]
      soundFX.playDu(i)
      setReceivedCount(i + 1)
      setFeed((prev) => [...prev.slice(-7), `${p.name} · ${p.mbti}`])
      await new Promise((r) => setTimeout(r, 95))
    }

    await new Promise((r) => setTimeout(r, 320))
    setBroadcasting(false)
    onBroadcastDone()
  }

  return (
    <div className="flex flex-1 items-center justify-center px-6 py-10">
      <motion.div
        initial={{ opacity: 0, y: 14, scale: 0.985 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.28, ease: [0.2, 0.8, 0.2, 1] }}
        className="relative w-full max-w-[600px] overflow-hidden rounded-[12px] border border-border-strong bg-surface p-8"
      >
        {/* Top meta */}
        <div className="mb-5 flex items-center justify-between">
          <span className="rounded-full border border-primary/30 bg-primary-soft px-2.5 py-0.5 text-[10.5px] font-semibold tracking-[0.12em] text-[#b4a9ff]">
            HIRING BRIEF
          </span>
          <span className="text-[11px] font-medium tracking-[0.1em] text-text-3 tabular-nums">
            STEP 01 / 02
          </span>
        </div>

        <h2 className="text-[22px] font-semibold tracking-tight text-text-1">
          发布你的桌面助理招聘岗位
        </h2>

        {/* Form fields */}
        <div className="mt-7 space-y-6">
          <div>
            <label htmlFor="brief-title" className="mb-2 block text-[12.5px] font-medium text-text-2">
              岗位名称
            </label>
            <input
              id="brief-title"
              value={brief.title}
              onChange={(e) => setBrief({ title: e.target.value })}
              className="w-full rounded-[12px] border border-border bg-bg px-3.5 py-2.5 text-[14px] text-text-1 placeholder:text-text-3 transition-colors focus:border-primary/70 focus:outline-none"
            />
          </div>

          <div>
            <div className="mb-2.5 flex items-center justify-between">
              <span className="text-[12.5px] font-medium text-text-2">性格倾向</span>
              <span className="text-[11.5px] text-text-3">可多选</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {STYLE_OPTIONS.map((opt) => {
                const active = brief.styles.includes(opt)
                return (
                  <button
                    key={opt}
                    type="button"
                    onClick={() => setBrief({ styles: toggleItem(brief.styles, opt) })}
                    className={cn(
                      'inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-[13px] transition-colors',
                      active
                        ? 'border-accent/45 bg-accent-soft text-text-1 font-medium'
                        : 'border-border bg-bg/60 text-text-2 hover:border-border-strong hover:text-text-1',
                    )}
                  >
                    <span
                      className={cn(
                        'h-1.5 w-1.5 rounded-full transition-colors',
                        active ? 'bg-accent' : 'bg-text-3/60',
                      )}
                    />
                    {opt}
                  </button>
                )
              })}
            </div>
          </div>

          <div>
            <div className="mb-2.5 flex items-center justify-between">
              <span className="text-[12.5px] font-medium text-text-2">核心协作诉求</span>
              <span className="text-[11.5px] text-text-3">可多选</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {NEED_OPTIONS.map((opt) => {
                const active = brief.needs.includes(opt)
                return (
                  <button
                    key={opt}
                    type="button"
                    onClick={() => setBrief({ needs: toggleItem(brief.needs, opt) })}
                    className={cn(
                      'inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-[13px] transition-colors',
                      active
                        ? 'border-primary/50 bg-primary-soft text-text-1 font-medium'
                        : 'border-border bg-bg/60 text-text-2 hover:border-border-strong hover:text-text-1',
                    )}
                  >
                    <span
                      className={cn(
                        'h-1.5 w-1.5 rounded-full transition-colors',
                        active ? 'bg-primary' : 'bg-text-3/60',
                      )}
                    />
                    {opt}
                  </button>
                )
              })}
            </div>
          </div>
        </div>

        {/* Actions */}
        <div className="mt-8 flex items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex h-11 items-center gap-1.5 rounded-[12px] border border-border px-4 text-[13px] font-medium text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
          >
            <ArrowLeft className="h-4 w-4" strokeWidth={1.75} />
            返回
          </button>
          <button
            type="button"
            onClick={startBroadcast}
            className="group inline-flex h-11 flex-1 items-center justify-center gap-2 rounded-[12px] bg-primary px-5 text-[14px] font-medium text-white transition-colors hover:bg-[#7b6cf0]"
          >
            <span>广播岗位，接收简历投递</span>
            <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" strokeWidth={1.85} />
          </button>
        </div>

        {/* Radar broadcast overlay */}
        <AnimatePresence>
          {broadcasting && (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-bg/95 p-6 text-center backdrop-blur-md"
            >
              <div className="relative mb-6 flex h-20 w-20 items-center justify-center">
                <span className="radar-ping absolute inset-0 rounded-full border border-accent/45" />
                <span
                  className="radar-ping absolute inset-0 rounded-full border border-primary/45"
                  style={{ animationDelay: '0.75s' }}
                />
                <span className="relative flex h-12 w-12 items-center justify-center rounded-full border border-accent/50 bg-accent-soft text-accent">
                  <Radio className="h-5 w-5" strokeWidth={1.75} />
                </span>
              </div>

              <div className="text-[14px] font-medium text-text-2">
                正在向本地候选池广播「{brief.title || '个人桌面助理'}」
              </div>
              <div className="mt-2 text-[28px] font-semibold tracking-tight text-text-1 tabular-nums">
                已收到 {receivedCount} / {PERSONA_RESUMES.length} 份简历
              </div>

              <div className="mt-5 flex max-w-[440px] flex-wrap justify-center gap-1.5">
                {feed.map((label, idx) => (
                  <motion.span
                    key={`${label}-${idx}`}
                    initial={{ opacity: 0, scale: 0.9 }}
                    animate={{ opacity: 1, scale: 1 }}
                    className="rounded-full border border-border-strong bg-surface-2 px-2.5 py-0.5 text-[11.5px] text-text-2"
                  >
                    {label}
                  </motion.span>
                ))}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </motion.div>
    </div>
  )
}
