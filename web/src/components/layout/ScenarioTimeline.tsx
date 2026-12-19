import { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowRight, ChevronLeft, ChevronRight, RotateCcw, X } from 'lucide-react'
import type { NavRoute } from '../../types'
import { useAppStore } from '../../stores/appStore'
import { usePetStore } from '../../stores/petStore'
import { useMemoryStore } from '../../stores/memoryStore'
import { useTasksStore } from '../../stores/tasksStore'
import { useSessionStore } from '../../stores/sessionStore'
import { usePrivacyStore } from '../../stores/privacyStore'
import { cn } from '../../lib/utils'

interface StepDef {
  step: string
  label: string
  caption: string
  ctaLabel?: string
  ctaRoute?: NavRoute
  run: () => void
}

const STEPS: StepDef[] = [
  {
    step: '01',
    label: '入座唤醒',
    caption: '识别到你坐到电脑前，播报昨日未完方案与 14:00 评审会',
    ctaLabel: '去工作台',
    ctaRoute: 'home',
    run: () => {
      const pet = usePetStore.getState()
      const mem = useMemoryStore.getState()
      const session = useSessionStore.getState()
      pet.setState('speaking')
      pet.showBubble({
        text: '早。方案第 6–7 页待收口，14:00 有线上评审。',
        source: 'calendar',
        isAlert: true,
        actions: [
          {
            label: '打开方案',
            primary: true,
            onClick: () => {
              useAppStore.getState().setRoute('conversation')
              pet.setState('idle')
            },
          },
          { label: '知道了', onClick: () => pet.setState('idle') },
        ],
      })
      mem.addMemory('episodic', '早间入座开工，已同步昨日方案进度', '摄像头 · user_present')
      session.appendMessage({
        role: 'assistant',
        content: '早。昨天《Q4 产品方案》第 6–7 页还差对比维度，另外 14:00 有线上评审（813 224）。',
        source: 'calendar',
        where: 'local',
        latencyMs: 360,
      })
    },
  },
  {
    step: '02',
    label: '习惯提醒',
    caption: '命中长期记忆，到点轻声问一句平时喝的美式',
    ctaLabel: '看记忆库',
    ctaRoute: 'memory',
    run: () => {
      const pet = usePetStore.getState()
      const session = useSessionStore.getState()
      const persona = useAppStore.getState().hiredPersona
      pet.setState('speaking')
      pet.showBubble({
        text: '平时这个点你已经喝上美式了，要去冲一杯吗？',
        source: 'memory',
        isAlert: true,
        actions: [
          {
            label: '去冲一杯',
            primary: true,
            onClick: () => {
              pet.setState('idle')
              session.appendMessage({ role: 'user', content: '行，我去冲杯美式' })
              session.appendMessage({
                role: 'assistant',
                content: '好，等你回来继续方案。',
                source: 'memory',
                where: 'local',
                latencyMs: 280,
              })
            },
          },
          { label: '今天喝茶', onClick: () => pet.setState('idle') },
        ],
      })
      session.appendMessage({
        role: 'assistant',
        content: persona?.coffeeTemplate || '平时这个点你都会喝一杯美式，今天还没喝，要去冲一杯吗？',
        source: 'memory',
        where: 'local',
        latencyMs: 310,
      })
    },
  },
  {
    step: '03',
    label: '卡壳介入',
    caption: '检测到停留在第 7 页对比表不动，主动给出维度建议',
    ctaLabel: '去会话',
    ctaRoute: 'conversation',
    run: () => {
      const pet = usePetStore.getState()
      const session = useSessionStore.getState()
      pet.setState('alert')
      pet.showBubble({
        text: '第 7 页停了 8 分钟，要我帮理对比维度吗？',
        source: 'screen',
        isAlert: true,
        actions: [
          {
            label: '理一下',
            primary: true,
            onClick: () => {
              useAppStore.getState().setRoute('conversation')
              session.sendUserMessage('这个再改一下对比表', { source: 'screen' })
            },
          },
          { label: '不用', onClick: () => pet.setState('idle') },
        ],
      })
      session.appendMessage({
        role: 'assistant',
        content: '看到你停在第 7 页对比表。建议只留「部署成本 / TTFT 延迟 / 隐私边界」三列，会更清晰。',
        source: 'screen',
        where: 'local',
        latencyMs: 390,
      })
    },
  },
  {
    step: '04',
    label: '脱敏派单',
    caption: '将竞品资料派发后台复核，敏感字段脱敏后同步写入隐私审计',
    ctaLabel: '看脱敏对照',
    ctaRoute: 'privacy',
    run: () => {
      const app = useAppStore.getState()
      const privacy = usePrivacyStore.getState()
      const session = useSessionStore.getState()
      const tasks = useTasksStore.getState()
      const pet = usePetStore.getState()

      const audit = privacy.appendAudit({
        task: '竞品对比表复核',
        chars: 1480,
        target: '云端 A',
        entitiesCount: 4,
        status: 'masked',
        originalText:
          '将明澈科技与远航数据的方案对比表发往复核，内部预算 ¥240,000，负责人王敏（139-1024-8820）。',
        maskedText:
          '将⟨ORG_1⟩与⟨ORG_2⟩的方案对比表发往复核，内部预算 ⟨AMOUNT_1⟩，负责人⟨PERSON_1⟩（⟨PHONE_1⟩）。',
        mappings: [
          { placeholder: '⟨ORG_1⟩', original: '明澈科技', kind: 'ORG' },
          { placeholder: '⟨ORG_2⟩', original: '远航数据', kind: 'ORG' },
          { placeholder: '⟨AMOUNT_1⟩', original: '¥240,000', kind: 'AMOUNT' },
          { placeholder: '⟨PERSON_1⟩', original: '王敏', kind: 'PERSON' },
          { placeholder: '⟨PHONE_1⟩', original: '139-1024-8820', kind: 'PHONE' },
        ],
      })

      if (!tasks.items.some((t) => t.title === '竞品对比表复核')) {
        tasks.addTask('竞品对比表复核', 'active', '已完成本地解析，云端脱敏复核完成')
      }

      session.appendMessage({
        role: 'tool',
        content: '',
        toolSummary: '读取 3 份竞品 · 脱敏调用云端 A · 1.9s',
        where: 'cloud',
        source: 'cloud',
        toolSteps: [
          { phase: 'plan', label: 'plan', detail: '拆解：提取 → 脱敏 → 对齐维度 → 回写', status: 'done', where: 'local', ms: 160 },
          { phase: 'dispatch', label: 'dispatch', detail: '已掩码 4 类敏感实体后发往云端 A', status: 'done', where: 'cloud', ms: 1080 },
          { phase: 'verify', label: 'verify', detail: '本地还原占位符并校验维度一致性', status: 'done', where: 'local', ms: 390 },
          { phase: 'commit', label: 'commit', detail: '已同步至任务与隐私审计', status: 'done', where: 'local', ms: 270 },
        ],
      })
      session.appendMessage({
        role: 'assistant',
        content: '竞品对比表已复核完成，敏感名称与预算已在本地脱敏。点击「云端」标签可查看对照。',
        source: 'cloud',
        where: 'cloud',
        auditId: audit.id,
        latencyMs: 1900,
      })

      pet.setState('idle')
      pet.showBubble({ text: '竞品对比已脱敏复核完成。', source: 'cloud' })
      app.addSavedMinutes(18)
    },
  },
]

export function ScenarioTimeline() {
  const open = useAppStore((s) => s.timelineOpen)
  const setOpen = useAppStore((s) => s.setTimelineOpen)
  const setRoute = useAppStore((s) => s.setRoute)

  const [stepIdx, setStepIdx] = useState(-1)

  const runStep = (idx: number) => {
    if (idx < 0 || idx >= STEPS.length) return
    setStepIdx(idx)
    STEPS[idx].run()
  }

  const current = stepIdx >= 0 ? STEPS[stepIdx] : null

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
          className="shrink-0 overflow-hidden border-b border-border bg-surface/95 backdrop-blur-md"
        >
          <div className="flex flex-col gap-2.5 px-6 py-3">
            {/* Top row: Title + manual step controls */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <span className="text-[12.5px] font-semibold text-text-1">
                  剧本：早间开工
                </span>
                <span className="text-[11.5px] text-text-3 tabular-nums">
                  {stepIdx >= 0 ? `${stepIdx + 1} / ${STEPS.length}` : '待开始'}
                </span>
              </div>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={stepIdx <= 0}
                  onClick={() => runStep(stepIdx - 1)}
                  className="inline-flex h-7 items-center gap-0.5 rounded-md border border-border bg-bg px-2 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1 disabled:opacity-35"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  上一步
                </button>

                <button
                  type="button"
                  disabled={stepIdx >= STEPS.length - 1}
                  onClick={() => runStep(stepIdx + 1)}
                  className="inline-flex h-7 items-center gap-0.5 rounded-md bg-primary px-2.5 text-[12px] font-medium text-white transition-colors hover:bg-[#7b6cf0] disabled:opacity-40"
                >
                  {stepIdx < 0 ? '开始第一步' : stepIdx >= STEPS.length - 1 ? '已结束' : '下一步'}
                  {stepIdx < STEPS.length - 1 && <ChevronRight className="h-3.5 w-3.5" />}
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setStepIdx(-1)
                    usePetStore.getState().setState('idle')
                    usePetStore.getState().clearBubble()
                  }}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-bg text-text-3 transition-colors hover:text-text-1"
                  title="重置"
                >
                  <RotateCcw className="h-3 w-3" />
                </button>

                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="ml-1 inline-flex h-7 w-7 items-center justify-center rounded-md text-text-3 transition-colors hover:bg-surface-2 hover:text-text-1"
                  title="收起"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {/* 4 crisp manual step pills */}
            <div className="flex items-center gap-2 overflow-x-auto pb-0.5">
              {STEPS.map((s, idx) => {
                const active = idx === stepIdx
                const done = idx < stepIdx
                return (
                  <button
                    key={s.step}
                    type="button"
                    onClick={() => runStep(idx)}
                    className={cn(
                      'flex shrink-0 items-center gap-2 rounded-full border px-3 py-1 text-[12px] transition-colors',
                      active
                        ? 'border-primary/60 bg-primary-soft text-text-1 font-medium'
                        : done
                          ? 'border-accent/35 bg-accent-soft/70 text-accent'
                          : 'border-border bg-bg text-text-3 hover:border-border-strong hover:text-text-2',
                    )}
                  >
                    <span className="font-mono text-[10.5px] tabular-nums">{s.step}</span>
                    <span>{s.label}</span>
                  </button>
                )
              })}
            </div>

            {/* Active node caption + direct jump CTA */}
            {current && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-text-2">
                <div>
                  <span className="font-mono text-accent tabular-nums">{current.step}</span>
                  <span className="mx-1.5 text-text-3">·</span>
                  <span>{current.caption}</span>
                </div>
                {current.ctaRoute && current.ctaLabel && (
                  <button
                    type="button"
                    onClick={() => setRoute(current.ctaRoute!)}
                    className="inline-flex items-center gap-1 text-[12px] font-medium text-primary hover:underline"
                  >
                    <span>{current.ctaLabel}</span>
                    <ArrowRight className="h-3 w-3" />
                  </button>
                )}
              </div>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
