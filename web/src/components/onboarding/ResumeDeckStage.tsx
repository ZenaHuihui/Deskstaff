import { useCallback, useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Check, Inbox, RotateCcw, Undo2, X } from 'lucide-react'
import type { Persona } from '../../types'
import { PERSONA_RESUMES, getPersonaById } from '../../data/resumes'
import { Portrait } from '../shared/Portrait'
import { InterviewModal } from './InterviewModal'
import { soundFX } from '../../lib/sound'
import { useAppStore } from '../../stores/appStore'
import { api } from '../../lib/api'
import { cn } from '../../lib/utils'

interface ResumeDeckStageProps {
  onHired: (persona: Persona) => void
}

const PRESET_ANGLES = [0, -2.4, 2.2, -3.8, 3.2, -1.6]

export function ResumeDeckStage({ onHired }: ResumeDeckStageProps) {
  const brief = useAppStore((s) => s.brief)
  const pushToast = useAppStore((s) => s.pushToast)
  const markRejected = useAppStore((s) => s.markRejected)

  const [deckIds, setDeckIds] = useState<string[]>(() => PERSONA_RESUMES.map((p) => p.id))
  const [trashedIds, setTrashedIds] = useState<string[]>([])
  const [interviewId, setInterviewId] = useState<string | null>(null)
  const [trashOpen, setTrashOpen] = useState(false)
  const [slamKey, setSlamKey] = useState(1)
  const [offering, setOffering] = useState<Persona | null>(null)

  const [dragZone, setDragZone] = useState<'none' | 'left' | 'right'>('none')
  const [gulping, setGulping] = useState(false)
  const [sparkKey, setSparkKey] = useState(0)
  const [isSlamming, setIsSlamming] = useState(true)
  const [showTicker, setShowTicker] = useState(false)
  const [flyDir, setFlyDir] = useState<'none' | 'left' | 'right'>('none')
  const [cardOffset, setCardOffset] = useState<{ x: number; y: number; rot: number; active: boolean }>({
    x: 0,
    y: 0,
    rot: 0,
    active: false,
  })

  const animatingRef = useRef(false)
  const hoverRef = useRef<{
    anchorX: number | null
    anchorY: number | null
    armedAt: number
    lastX: number | null
    lastTime: number
    velocityX: number
    readyAt: number
    dragging: boolean
    startX: number
    startY: number
  }>({
    anchorX: null,
    anchorY: null,
    armedAt: 0,
    lastX: null,
    lastTime: 0,
    velocityX: 0,
    readyAt: Date.now() + 500,
    dragging: false,
    startX: 0,
    startY: 0,
  })

  const topPersona = deckIds.length > 0 ? getPersonaById(deckIds[0]) : undefined
  const interviewingPersona = interviewId ? getPersonaById(interviewId) || null : null

  // Play signature bottom-to-top slam-in wave + synced "du-du-du" chimes + incoming ticker
  useEffect(() => {
    setIsSlamming(true)
    setShowTicker(true)
    const timers: number[] = []
    for (let i = 0; i < 6; i++) {
      timers.push(window.setTimeout(() => soundFX.playDu(i), i * 80))
    }
    // Hand off transform control back to hover-to-swipe smoothly after final card lands
    timers.push(
      window.setTimeout(() => {
        setIsSlamming(false)
        hoverRef.current.readyAt = Date.now() + 260
      }, 940),
    )
    timers.push(window.setTimeout(() => setShowTicker(false), 3200))
    return () => timers.forEach((t) => window.clearTimeout(t))
  }, [slamKey])

  const resetPointer = useCallback(() => {
    hoverRef.current.anchorX = null
    hoverRef.current.anchorY = null
    hoverRef.current.armedAt = 0
    hoverRef.current.dragging = false
    setCardOffset({ x: 0, y: 0, rot: 0, active: false })
    setDragZone('none')
  }, [])

  const executeLeft = useCallback(
    (persona: Persona) => {
      if (animatingRef.current) return
      animatingRef.current = true
      setFlyDir('left')
      setDragZone('left')
      soundFX.playTrash()

      window.setTimeout(() => {
        setGulping(true)
        setSparkKey((k) => k + 1)
        window.setTimeout(() => setGulping(false), 450)
      }, 170)

      window.setTimeout(() => {
        setDeckIds((prev) => prev.filter((id) => id !== persona.id))
        setTrashedIds((prev) => (prev.includes(persona.id) ? prev : [persona.id, ...prev]))
        markRejected(persona.id)
        api.rejectPersona(persona.id).catch(() => {})
        setFlyDir('none')
        resetPointer()
        hoverRef.current.readyAt = Date.now() + 450
        animatingRef.current = false
        pushToast({
          message: `已淘汰「${persona.name}」：${persona.trashQuip}`,
          durationMs: 2800,
        })
      }, 390)
    },
    [markRejected, pushToast, resetPointer],
  )

  const executeRight = useCallback(
    (persona: Persona) => {
      if (animatingRef.current) return
      animatingRef.current = true
      setFlyDir('right')
      setDragZone('right')
      soundFX.playAccept()

      window.setTimeout(() => {
        setFlyDir('none')
        resetPointer()
        animatingRef.current = false
        setInterviewId(persona.id)
      }, 310)
    },
    [resetPointer],
  )

  // Keyboard ← / → shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (interviewId || trashOpen || offering || !topPersona) return
      if (e.key === 'ArrowLeft') {
        e.preventDefault()
        executeLeft(topPersona)
      } else if (e.key === 'ArrowRight') {
        e.preventDefault()
        executeRight(topPersona)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [executeLeft, executeRight, interviewId, offering, topPersona, trashOpen])

  const handleHire = (persona: Persona) => {
    setInterviewId(null)
    setOffering(persona)
    soundFX.playHire()
    window.setTimeout(() => {
      setOffering(null)
      onHired(persona)
    }, 1250)
  }

  const replayAll = () => {
    setDeckIds(PERSONA_RESUMES.map((p) => p.id))
    setTrashedIds([])
    setSlamKey((k) => k + 1)
    resetPointer()
    pushToast({ message: '已重新投递全部 12 份简历' })
  }

  // Hover-to-swipe physics (600ms arm delay + 56px reading deadzone + vertical-read protection)
  const onTopPointerEnter = (e: React.PointerEvent) => {
    if (e.pointerType === 'touch' || animatingRef.current) return
    const h = hoverRef.current
    h.anchorX = e.clientX
    h.anchorY = e.clientY
    h.armedAt = Math.max(h.readyAt, Date.now() + 600)
    h.lastX = e.clientX
    h.lastTime = performance.now()
    h.velocityX = 0
  }

  const onTopPointerLeave = () => {
    if (!hoverRef.current.dragging && !animatingRef.current) {
      resetPointer()
    }
  }

  const onTopPointerDown = (e: React.PointerEvent) => {
    if (animatingRef.current) return
    const h = hoverRef.current
    h.dragging = true
    h.anchorX = null
    h.startX = e.clientX
    h.startY = e.clientY
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }

  const onTopPointerMove = (e: React.PointerEvent) => {
    if (animatingRef.current || !topPersona) return
    const h = hoverRef.current

    if (h.dragging) {
      const dx = e.clientX - h.startX
      const dy = (e.clientY - h.startY) * 0.28
      setCardOffset({ x: dx, y: dy, rot: dx * 0.055, active: true })
      setDragZone(dx < -16 ? 'left' : dx > 16 ? 'right' : 'none')
      return
    }

    if (e.pointerType === 'touch') return
    const nowPerf = performance.now()
    const nowMs = Date.now()

    if (h.anchorX === null) {
      h.anchorX = e.clientX
      h.anchorY = e.clientY
      h.armedAt = Math.max(h.readyAt, nowMs + 600)
      h.lastX = e.clientX
      h.lastTime = nowPerf
      h.velocityX = 0
      return
    }

    if (nowMs < h.armedAt) {
      h.anchorX = e.clientX
      h.anchorY = e.clientY
      h.lastX = e.clientX
      h.lastTime = nowPerf
      h.velocityX = 0
      return
    }

    const dt = Math.max(nowPerf - h.lastTime, 1)
    h.velocityX = (e.clientX - (h.lastX ?? e.clientX)) / dt
    h.lastX = e.clientX
    h.lastTime = nowPerf

    const rawDx = e.clientX - h.anchorX
    const rawDy = e.clientY - (h.anchorY ?? e.clientY)

    // Reading vertically resets anchor so paper stays rock steady
    if (Math.abs(rawDy) > Math.abs(rawDx) * 0.9 && Math.abs(rawDx) < 95) {
      h.anchorX = e.clientX
      h.anchorY = e.clientY
      setCardOffset({ x: 0, y: 0, rot: 0, active: false })
      setDragZone('none')
      return
    }

    const DEADZONE = 56
    if (Math.abs(rawDx) <= DEADZONE) {
      setCardOffset({ x: 0, y: 0, rot: 0, active: false })
      setDragZone('none')
      return
    }

    const effDx = rawDx > 0 ? rawDx - DEADZONE : rawDx + DEADZONE
    setCardOffset({ x: effDx * 0.82, y: 0, rot: effDx * 0.036, active: true })
    setDragZone(effDx < -12 ? 'left' : effDx > 12 ? 'right' : 'none')

    if (effDx < -155 || (effDx < -105 && h.velocityX < -0.72)) {
      executeLeft(topPersona)
    } else if (effDx > 155 || (effDx > 105 && h.velocityX > 0.72)) {
      executeRight(topPersona)
    }
  }

  const onTopPointerUp = () => {
    const h = hoverRef.current
    if (!h.dragging || !topPersona) return
    h.dragging = false
    if (cardOffset.x < -105) {
      executeLeft(topPersona)
    } else if (cardOffset.x > 105) {
      executeRight(topPersona)
    } else {
      resetPointer()
    }
  }

  const visibleSlice = deckIds.slice(0, 6)
  const passProgress = cardOffset.x < -12 ? Math.min(Math.abs(cardOffset.x) / 110, 1) : flyDir === 'left' ? 1 : 0
  const acceptProgress = cardOffset.x > 12 ? Math.min(Math.abs(cardOffset.x) / 110, 1) : flyDir === 'right' ? 1 : 0

  return (
    <div className="mx-auto flex w-full max-w-[1260px] flex-1 flex-col justify-center px-6 py-5">
      {/* Header strip */}
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="mb-1.5 flex items-center gap-2">
            <span className="rounded-full border border-primary/30 bg-primary-soft px-2.5 py-0.5 text-[10.5px] font-semibold tracking-[0.1em] text-[#b4a9ff]">
              STEP 02 / 02
            </span>
            <span className="text-[12px] text-text-3">{brief.title}</span>
          </div>
          <h2 className="text-[20px] font-semibold tracking-tight text-text-1">
            悬停左滑淘汰 · 右滑进入实时面试
          </h2>
          <p className="mt-0.5 text-[12.5px] text-text-2">
            无需按下鼠标，停顿 0.6s 后轻扫即可筛选，也支持方向键 <kbd className="rounded border border-border-strong bg-surface-2 px-1.5 py-0.5 text-[11px] font-mono">←</kbd>{' '}
            <kbd className="rounded border border-border-strong bg-surface-2 px-1.5 py-0.5 text-[11px] font-mono">→</kbd>
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-3 rounded-[10px] border border-border bg-surface px-3.5 py-1.5 text-[12px] tabular-nums">
            <span className="text-text-3">
              待审 <strong className="ml-1 text-text-1">{deckIds.length}</strong>
            </span>
            <span className="h-3 w-px bg-border" />
            <button
              type="button"
              onClick={() => setTrashOpen(true)}
              className="text-text-3 transition-colors hover:text-warn"
            >
              已淘汰 <strong className="ml-1 text-warn">{trashedIds.length}</strong>
            </button>
          </div>
          <button
            type="button"
            onClick={replayAll}
            className="inline-flex h-[34px] items-center gap-1.5 rounded-[10px] border border-border bg-surface px-3 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
          >
            <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} />
            重播投递潮
          </button>
        </div>
      </div>

      {/* 3-column arena: Trash Zone | A4 Paper Stack | Accept Portal */}
      <div className="grid items-center gap-6 lg:grid-cols-[200px_1fr_200px]">
        {/* Left: Trash Drop Zone with animated lid + spark burst */}
        <button
          type="button"
          onClick={() => setTrashOpen(true)}
          className={cn(
            'group relative hidden h-[260px] flex-col items-center justify-center rounded-[12px] border border-dashed px-4 text-center transition-all duration-200 lg:flex',
            dragZone === 'left'
              ? 'border-warn/80 bg-warn-soft scale-[1.03]'
              : 'border-border-strong bg-surface/50 hover:border-warn/50 hover:bg-warn-soft/50',
          )}
        >
          <div className={cn('relative flex h-20 w-20 flex-col items-center justify-end', gulping && 'trash-gulp')}>
            {/* Animated lid */}
            <span
              className={cn(
                'mb-1 h-2.5 w-14 origin-bottom-left rounded-t-md rounded-b-sm transition-transform duration-200',
                dragZone === 'left' || gulping
                  ? 'trash-lid-open bg-warn'
                  : 'bg-text-3/80 group-hover:trash-lid-open group-hover:bg-warn/90',
              )}
            />
            {/* Body */}
            <div
              className={cn(
                'flex h-12 w-12 items-center justify-evenly rounded-b-lg rounded-t-sm border transition-colors',
                dragZone === 'left' || gulping
                  ? 'border-warn/60 bg-warn/30'
                  : 'border-border-strong bg-surface-2',
              )}
            >
              <span className="h-6 w-0.5 rounded-full bg-white/30" />
              <span className="h-6 w-0.5 rounded-full bg-white/30" />
              <span className="h-6 w-0.5 rounded-full bg-white/30" />
            </div>

            {/* Paper shred sparks on gulp */}
            {sparkKey > 0 && (
              <div key={sparkKey} className="pointer-events-none absolute -top-2 inset-x-0">
                {[
                  ['-28px', '-24px'],
                  ['24px', '-26px'],
                  ['-16px', '-38px'],
                  ['18px', '-36px'],
                  ['0px', '-42px'],
                ].map(([tx, ty], i) => (
                  <span
                    key={i}
                    className="trash-spark absolute left-1/2 top-4 h-1.5 w-1.5 -translate-x-1/2 rounded-[1px] bg-warn"
                    style={{ '--tx': tx, '--ty': ty } as React.CSSProperties}
                  />
                ))}
              </div>
            )}
          </div>
          <div className="mt-4 text-[13.5px] font-medium text-text-1">左滑淘汰</div>
          <div className="mt-1 text-[11.5px] text-text-3 tabular-nums">
            已淘汰 {trashedIds.length} 份 · 点击捞回
          </div>
        </button>

        {/* Center: Crisp A4 Sharp-Corner Stack */}
        <div className="flex flex-col items-center gap-5">
          <div className="relative h-[596px] w-[min(426px,92vw)]">
            {deckIds.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center rounded-[12px] border border-dashed border-border-strong bg-surface p-8 text-center">
                <Inbox className="h-9 w-9 text-text-3" strokeWidth={1.5} />
                <div className="mt-3 text-[16px] font-semibold text-text-1">
                  12 份简历已筛选完成
                </div>
                <p className="mt-1.5 text-[13px] text-text-2">
                  可打开回收站捞回候选人，或重置重新挑选。
                </p>
                <div className="mt-5 flex items-center gap-2.5">
                  <button
                    type="button"
                    onClick={replayAll}
                    className="rounded-lg bg-primary px-4 py-2 text-[13px] font-medium text-white hover:bg-[#7b6cf0]"
                  >
                    重置 12 份简历
                  </button>
                  <button
                    type="button"
                    onClick={() => setTrashOpen(true)}
                    className="rounded-lg border border-border bg-surface-2 px-4 py-2 text-[13px] text-text-1 hover:border-border-strong"
                  >
                    回收站 ({trashedIds.length})
                  </button>
                </div>
              </div>
            ) : (
              [...visibleSlice].reverse().map((id) => {
                const idx = visibleSlice.indexOf(id)
                const r = getPersonaById(id)
                if (!r) return null
                const isTop = idx === 0
                const offsetY = idx * 8
                const scale = 1 - idx * 0.03
                const rot = PRESET_ANGLES[idx] || 0
                const num = String(PERSONA_RESUMES.findIndex((p) => p.id === r.id) + 1).padStart(2, '0')

                let transform = `translate3d(0, ${offsetY}px, 0) scale(${scale}) rotate(${rot}deg)`
                let opacity = idx > 4 ? 0.65 : 1
                let transition = 'transform 320ms cubic-bezier(0.2, 0.8, 0.2, 1), opacity 260ms ease'

                if (isTop) {
                  if (flyDir === 'left') {
                    transform = 'translate3d(-480px, 84px, 0) scale(0.18) rotate(-36deg)'
                    opacity = 0
                    transition = 'transform 400ms cubic-bezier(0.55, -0.1, 0.78, 0.85), opacity 380ms ease'
                  } else if (flyDir === 'right') {
                    transform = 'translate3d(480px, -24px, 0) scale(0.84) rotate(18deg)'
                    opacity = 0
                    transition = 'transform 320ms cubic-bezier(0.2, 0.8, 0.2, 1), opacity 300ms ease'
                  } else if (cardOffset.active) {
                    transform = `translate3d(${cardOffset.x}px, ${cardOffset.y}px, 0) rotate(${cardOffset.rot}deg)`
                    transition = hoverRef.current.dragging ? 'none' : 'transform 60ms linear'
                  }
                }

                const fromX = (idx % 2 === 0 ? -1 : 1) * (44 + idx * 24)
                const fromRot = (idx % 2 === 0 ? -1 : 1) * (12 + idx * 3)
                const slamDelayMs = (visibleSlice.length - 1 - idx) * 75

                return (
                  <article
                    key={`${slamKey}-${r.id}`}
                    onPointerEnter={isTop && !isSlamming ? onTopPointerEnter : undefined}
                    onPointerLeave={isTop && !isSlamming ? onTopPointerLeave : undefined}
                    onPointerDown={isTop && !isSlamming ? onTopPointerDown : undefined}
                    onPointerMove={isTop && !isSlamming ? onTopPointerMove : undefined}
                    onPointerUp={isTop && !isSlamming ? onTopPointerUp : undefined}
                    onPointerCancel={isTop && !isSlamming ? onTopPointerUp : undefined}
                    className={cn(
                      'a4-paper absolute inset-0 flex select-none flex-col gap-2 overflow-hidden px-6 py-4 touch-none',
                      isTop ? 'cursor-grab active:cursor-grabbing' : 'pointer-events-none',
                      isSlamming && 'slam-in-card',
                    )}
                    style={
                      {
                        '--stack-y': `${offsetY}px`,
                        '--stack-scale': `${scale}`,
                        '--stack-rot': `${rot}deg`,
                        '--from-x': `${fromX}px`,
                        '--from-rot': `${fromRot}deg`,
                        animationDelay: isSlamming ? `${slamDelayMs}ms` : undefined,
                        transform: isSlamming ? undefined : transform,
                        opacity: isSlamming ? undefined : opacity,
                        transition: isSlamming ? undefined : transition,
                        zIndex: 20 - idx,
                      } as React.CSSProperties
                    }
                  >
                    {/* Swipe stamps */}
                    {isTop && (
                      <>
                        <div
                          className="pointer-events-none absolute right-5 top-7 z-10 rotate-[10deg] border-2 border-[#dc2626] bg-[#fef2f2]/95 px-3 py-1 text-[13px] font-black tracking-[0.08em] text-[#dc2626]"
                          style={{ opacity: passProgress }}
                        >
                          PASS · 淘汰
                        </div>
                        <div
                          className="pointer-events-none absolute left-5 top-7 z-10 -rotate-[10deg] border-2 border-[#059669] bg-[#ecfdf5]/95 px-3 py-1 text-[13px] font-black tracking-[0.08em] text-[#059669]"
                          style={{ opacity: acceptProgress }}
                        >
                          约面试 · INTERVIEW
                        </div>
                      </>
                    )}

                    {/* Top A4 document metadata */}
                    <div className="flex items-center justify-between border-b border-slate-200 pb-1.5 text-[9.5px] font-semibold tracking-[0.1em] text-slate-500 tabular-nums">
                      <span>CURRICULUM VITAE · #{num}</span>
                      <span>待审 {deckIds.length - idx} / {PERSONA_RESUMES.length}</span>
                    </div>

                    {/* Header + 2-inch sharp ID photo */}
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-baseline gap-2">
                          <span className="text-[21px] font-bold tracking-tight text-slate-950">
                            {r.name}
                          </span>
                          <span className="text-[11px] font-medium text-slate-500">
                            {r.englishName}
                          </span>
                          <span
                            className="px-1.5 py-0.5 text-[9.5px] font-bold tracking-wider text-white"
                            style={{ backgroundColor: r.badgeColor }}
                          >
                            {r.mbti}
                          </span>
                        </div>
                        <div className="mt-1 text-[11.5px] font-semibold text-slate-800">
                          求职意向：{r.personalityType} · 桌面私人 Staff
                        </div>
                        <div className="mt-0.5 text-[10.5px] text-slate-500">
                          {r.experience}
                        </div>
                      </div>
                      <Portrait
                        id={r.id}
                        className="h-[78px] w-[66px] border border-slate-300 bg-slate-100"
                      />
                    </div>

                    <div className="h-[1px] bg-slate-900/15" />

                    {/* Summary */}
                    <div>
                      <div className="mb-1 border-l-2 border-slate-900 pl-2 text-[10px] font-bold tracking-[0.08em] text-slate-900">
                        个人简介
                      </div>
                      <p className="text-[11.5px] leading-[1.45] text-slate-700">{r.summary}</p>
                      <div className="mt-1.5 border-l-2 border-indigo-600 bg-slate-100 px-2.5 py-1 text-[11px] italic text-slate-800">
                        {r.catchphrase}
                      </div>
                    </div>

                    {/* Experiences */}
                    <div>
                      <div className="mb-1 border-l-2 border-slate-900 pl-2 text-[10px] font-bold tracking-[0.08em] text-slate-900">
                        核心履历
                      </div>
                      <div className="space-y-1.5">
                        {r.experiences.map((exp) => (
                          <div key={exp.period}>
                            <div className="flex items-baseline justify-between gap-2">
                              <span className="text-[11px] font-semibold text-slate-900">
                                {exp.role}
                              </span>
                              <span className="whitespace-nowrap text-[9.5px] font-medium text-slate-500 tabular-nums">
                                {exp.period}
                              </span>
                            </div>
                            <p className="text-[10.5px] leading-[1.38] text-slate-600">
                              {exp.detail}
                            </p>
                          </div>
                        ))}
                      </div>
                    </div>

                    {/* Specialties */}
                    <div>
                      <div className="mb-1 border-l-2 border-slate-900 pl-2 text-[10px] font-bold tracking-[0.08em] text-slate-900">
                        核心能力
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {r.specialties.map((s) => (
                          <span
                            key={s}
                            className="border border-slate-300 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700"
                          >
                            {s}
                          </span>
                        ))}
                      </div>
                    </div>

                    {/* Footer hint */}
                    <div className="mt-auto flex items-center justify-between border-t border-slate-200 pt-1.5 text-[10px] font-medium text-slate-400">
                      <span>← 左滑淘汰</span>
                      <span>右滑面试 →</span>
                    </div>
                  </article>
                )
              })
            )}
          </div>

          {/* Crisp minimal action controls */}
          <div className="flex items-center gap-4">
            <button
              type="button"
              disabled={!topPersona}
              onClick={() => topPersona && executeLeft(topPersona)}
              className="flex h-12 w-12 items-center justify-center rounded-full border border-warn/35 bg-warn-soft text-warn transition-all hover:scale-105 hover:bg-warn/20 disabled:opacity-40"
              title="淘汰 (←)"
            >
              <X className="h-5 w-5" strokeWidth={2} />
            </button>
            <button
              type="button"
              onClick={() => setTrashOpen(true)}
              className="flex h-9 items-center gap-1.5 rounded-full border border-border bg-surface px-3.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
            >
              <Undo2 className="h-3.5 w-3.5" strokeWidth={1.75} />
              回收站 ({trashedIds.length})
            </button>
            <button
              type="button"
              disabled={!topPersona}
              onClick={() => topPersona && executeRight(topPersona)}
              className="flex h-12 w-12 items-center justify-center rounded-full border border-accent/40 bg-accent-soft text-accent transition-all hover:scale-105 hover:bg-accent/20 disabled:opacity-40"
              title="约面试 (→)"
            >
              <Check className="h-5 w-5" strokeWidth={2.2} />
            </button>
          </div>
        </div>

        {/* Right: Interview Drop Zone */}
        <div
          className={cn(
            'hidden h-[260px] flex-col items-center justify-center rounded-[12px] border border-dashed px-4 text-center transition-all duration-200 lg:flex',
            dragZone === 'right'
              ? 'border-accent/80 bg-accent-soft scale-[1.02]'
              : 'border-border-strong bg-surface/50',
          )}
        >
          <div
            className={cn(
              'flex h-14 w-14 items-center justify-center rounded-2xl border transition-colors',
              dragZone === 'right'
                ? 'border-accent/60 bg-accent/20 text-accent'
                : 'border-border-strong bg-surface-2 text-text-2',
            )}
          >
            <Check className="h-6 w-6" strokeWidth={1.9} />
          </div>
          <div className="mt-4 text-[13.5px] font-medium text-text-1">右滑约面试</div>
          <div className="mt-1 text-[11.5px] text-text-3">
            进入实时面试间<br />满意即可正式录用
          </div>
        </div>
      </div>

      {/* Incoming ticker pill (synced with slam-in wave) */}
      <AnimatePresence>
        {showTicker && (
          <motion.div
            initial={{ opacity: 0, y: 12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.96 }}
            transition={{ duration: 0.2, ease: [0.2, 0.8, 0.2, 1] }}
            className="pointer-events-none fixed bottom-6 left-1/2 z-40 -translate-x-1/2 rounded-full border border-accent/35 bg-surface/95 px-4 py-1.5 text-[12.5px] font-medium text-text-1 shadow-overlay backdrop-blur-md tabular-nums"
          >
            <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full bg-accent" />
            12 份候选人简历已堆叠到位 · 悬停左滑淘汰 / 右滑面试
          </motion.div>
        )}
      </AnimatePresence>

      {/* Live Interview Modal */}
      <InterviewModal
        persona={interviewingPersona}
        onCloseToDeck={() => setInterviewId(null)}
        onReject={(p) => {
          setInterviewId(null)
          setDeckIds((prev) => prev.filter((id) => id !== p.id))
          setTrashedIds((prev) => (prev.includes(p.id) ? prev : [p.id, ...prev]))
          markRejected(p.id)
          api.rejectPersona(p.id).catch(() => {})
          soundFX.playTrash()
          pushToast({ message: `已淘汰「${p.name}」并销毁临时面试记忆` })
        }}
        onHire={handleHire}
      />

      {/* Trash Recovery Modal */}
      <AnimatePresence>
        {trashOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-[85] flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm"
            onClick={() => setTrashOpen(false)}
          >
            <motion.div
              initial={{ opacity: 0, y: 12, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 8, scale: 0.98 }}
              onClick={(e) => e.stopPropagation()}
              className="flex max-h-[78vh] w-full max-w-[520px] flex-col overflow-hidden rounded-[12px] border border-border-strong bg-surface shadow-float"
            >
              <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
                <div>
                  <div className="text-[14px] font-semibold text-text-1">回收站</div>
                  <div className="text-[11.5px] text-text-3">可随时将候选人捞回牌堆顶部</div>
                </div>
                <button
                  type="button"
                  onClick={() => setTrashOpen(false)}
                  className="rounded-md p-1 text-text-3 hover:bg-surface-2 hover:text-text-1"
                >
                  <X className="h-4 w-4" strokeWidth={1.75} />
                </button>
              </div>
              <div className="flex-1 space-y-2 overflow-y-auto p-4">
                {trashedIds.length === 0 ? (
                  <div className="py-12 text-center text-[13px] text-text-3">
                    回收站为空
                  </div>
                ) : (
                  trashedIds.map((id) => {
                    const p = getPersonaById(id)
                    if (!p) return null
                    return (
                      <div
                        key={id}
                        className="flex items-center justify-between gap-3 rounded-[10px] border border-border bg-bg/70 p-3"
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <Portrait
                            id={p.id}
                            bg={p.avatarBg}
                            className="h-11 w-9 border border-border"
                          />
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 text-[13.5px] font-medium text-text-1">
                              <span>{p.name}</span>
                              <span className="text-[10.5px] text-text-3">{p.mbti}</span>
                            </div>
                            <div className="truncate text-[11.5px] text-text-3">{p.trashQuip}</div>
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            setTrashedIds((prev) => prev.filter((x) => x !== id))
                            setDeckIds((prev) => (prev.includes(id) ? prev : [id, ...prev]))
                            pushToast({ message: `已捞回「${p.name}」至牌堆顶` })
                          }}
                          className="shrink-0 rounded-lg border border-border bg-surface-2 px-2.5 py-1 text-[12px] text-text-1 transition-colors hover:border-primary/50"
                        >
                          捞回
                        </button>
                      </div>
                    )
                  })
                )}
              </div>
              <div className="flex items-center justify-between border-t border-border px-5 py-3">
                <button
                  type="button"
                  disabled={trashedIds.length === 0}
                  onClick={() => {
                    setDeckIds((prev) => [...trashedIds, ...prev])
                    setTrashedIds([])
                    pushToast({ message: '已全部捞回牌堆' })
                  }}
                  className="text-[12.5px] text-text-2 hover:text-text-1 disabled:opacity-40"
                >
                  全部捞回
                </button>
                <button
                  type="button"
                  onClick={() => setTrashOpen(false)}
                  className="rounded-lg bg-primary px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#7b6cf0]"
                >
                  继续筛选
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* OFFER GRANTED Stamp Transition */}
      <AnimatePresence>
        {offering && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-[95] flex items-center justify-center bg-bg/90 backdrop-blur-md"
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.94, y: 12 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              transition={{ duration: 0.28, ease: [0.2, 0.8, 0.2, 1] }}
              className="flex flex-col items-center rounded-[12px] border border-border-strong bg-surface px-12 py-9 text-center shadow-float"
            >
              <motion.span
                initial={{ scale: 1.5, opacity: 0, rotate: -6 }}
                animate={{ scale: 1, opacity: 1, rotate: -2 }}
                transition={{ delay: 0.1, duration: 0.26, ease: [0.2, 0.8, 0.2, 1] }}
                className="mb-5 rounded-md border-2 border-accent bg-accent-soft px-4 py-1 text-[12px] font-bold tracking-[0.16em] text-accent"
              >
                OFFER GRANTED
              </motion.span>
              <Portrait
                id={offering.id}
                bg={offering.avatarBg}
                className="h-[92px] w-[78px] border border-border-strong"
              />
              <h3 className="mt-4 text-[20px] font-semibold text-text-1">
                {offering.name} · {offering.mbti}
              </h3>
              <p className="mt-1.5 text-[13px] text-text-2">
                正在同步人格特征向量至后端并准备入职引导…
              </p>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
