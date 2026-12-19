import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Brain, Maximize2, Moon, Settings, SlidersHorizontal } from 'lucide-react'
import type { PetState } from '../../types'
import { usePetStore } from '../../stores/petStore'
import { useAppStore } from '../../stores/appStore'
import { useSessionStore } from '../../stores/sessionStore'
import { SourceBadge } from '../shared/SourceBadge'
import { cn } from '../../lib/utils'

const STATE_LABEL: Record<PetState, string> = {
  idle: '待机',
  listening: '倾听中',
  thinking: '思考中',
  speaking: '说话中',
  working: '敲代码中',
  alert: '提醒中',
  sleep: '趴桌休眠',
}

const STATE_ACCENT: Record<PetState, string> = {
  idle: '#22E0D0',
  listening: '#6C5CE7',
  thinking: '#8B7BFF',
  speaking: '#6C5CE7',
  working: '#22E0D0',
  alert: '#FF6B6B',
  sleep: '#8B93B0',
}

/** Matching cartoon stick-figure sitting at a laptop desk (mirrors desktop/pet.py) */
export function StickmanAvatar({ state }: { state: PetState }) {
  const accent = STATE_ACCENT[state]
  const isSleep = state === 'sleep'
  const isWorking = state === 'working'
  const isThinking = state === 'thinking'
  const isAlert = state === 'alert'
  const isSpeaking = state === 'speaking'
  const isListening = state === 'listening'

  const leanX = isListening ? 5 : isWorking ? 4 : isThinking ? -2 : isSleep ? 16 : 0
  const headY = isSleep ? 54 : isWorking ? 34 : 31
  const headX = 36 + leanX

  return (
    <svg viewBox="0 0 96 76" className="h-[58px] w-[74px]" aria-hidden="true">
      {/* Floor */}
      <line x1="12" y1="68" x2="84" y2="68" stroke="#3E4760" strokeWidth="2" strokeLinecap="round" />

      {/* Chair */}
      <g stroke="#5E6884" strokeWidth="2.2" strokeLinecap="round" fill="none">
        <line x1="20" y1="54" x2="35" y2="54" />
        <line x1="20" y1="54" x2="18" y2="39" />
        <line x1="27" y1="54" x2="27" y2="68" />
        <line x1="21" y1="68" x2="33" y2="68" />
      </g>

      {/* Desk */}
      <g stroke="#B9C2D8" strokeWidth="2.4" strokeLinecap="round" fill="none">
        <line x1="48" y1="51" x2="84" y2="51" />
        <line x1="52" y1="51" x2="52" y2="68" />
        <line x1="80" y1="51" x2="80" y2="68" />
      </g>

      {/* Coffee mug */}
      <rect x="74" y="44" width="6" height="7" rx="1.2" fill="#1B2130" stroke="#B9C2D8" strokeWidth="1.2" />

      {/* Laptop + screen glow */}
      {!isSleep && (
        <polygon
          points="66,50 70,38 50,35 50,50"
          fill={accent}
          opacity="0.18"
        />
      )}
      <line x1="54" y1="50" x2="67" y2="50" stroke="#F2F4FA" strokeWidth="2" strokeLinecap="round" />
      <line x1="66" y1="50" x2={isSleep ? '69' : '71'} y2={isSleep ? '42' : '37'} stroke="#F2F4FA" strokeWidth="2" strokeLinecap="round" />
      {!isSleep && (
        <line x1="65" y1="48" x2="69.5" y2="39" stroke={accent} strokeWidth="1.6" strokeLinecap="round" />
      )}

      {/* Legs */}
      <g stroke="#F2F4FA" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" fill="none">
        <polyline points="29,51 42,53 44,67" />
      </g>

      {/* Torso */}
      <line
        x1="29"
        y1="51"
        x2={31 + leanX * 0.55}
        y2={isSleep ? 50 : 39}
        stroke="#F2F4FA"
        strokeWidth="3"
        strokeLinecap="round"
      />
      {/* Tie accent */}
      <line
        x1={32 + leanX * 0.5}
        y1={isSleep ? 49 : 41}
        x2={31.5 + leanX * 0.3}
        y2={isSleep ? 51 : 47}
        stroke={accent}
        strokeWidth="1.8"
        strokeLinecap="round"
      />

      {/* Arms */}
      <g stroke="#F2F4FA" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" fill="none">
        {isSleep ? (
          <polyline points="39,49 52,49 60,49" />
        ) : isThinking ? (
          <polyline points={`32,42 44,44 ${headX + 3},${headY + 7}`} />
        ) : isAlert ? (
          <polyline points="30,40 21,32 18,20" />
        ) : isSpeaking ? (
          <polyline points="33,41 44,42 50,35" />
        ) : (
          <polyline
            points={isWorking ? '33,41 47,46 57,49' : '33,41 46,47 56,49'}
          />
        )}
      </g>

      {/* Head */}
      <circle cx={headX} cy={headY} r="9.5" fill="#141925" stroke="#F2F4FA" strokeWidth="2.4" />
      {/* Hair tuft */}
      <path
        d={`M ${headX - 4} ${headY - 9.5} Q ${headX} ${headY - 14} ${headX + 4} ${headY - 9.5}`}
        fill="none"
        stroke="#F2F4FA"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      {/* Headset */}
      <path
        d={`M ${headX - 9.5} ${headY} A 10 10 0 0 1 ${headX - 1} ${headY - 10}`}
        fill="none"
        stroke={accent}
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <circle cx={headX - 9.5} cy={headY + 0.5} r="2.1" fill={accent} />

      {/* Eyes */}
      {isSleep ? (
        <g stroke="#F2F4FA" strokeWidth="1.6" strokeLinecap="round">
          <line x1={headX - 3} y1={headY} x2={headX} y2={headY} />
          <line x1={headX + 3} y1={headY} x2={headX + 6} y2={headY} />
        </g>
      ) : (
        <g fill="#F2F4FA">
          <circle cx={headX - 1.5} cy={headY - 0.5} r={isAlert ? 1.8 : 1.4} />
          <circle cx={headX + 4.5} cy={headY - 0.5} r={isAlert ? 1.8 : 1.4} />
        </g>
      )}

      {/* Speaking mouth / subtle smile */}
      {isSpeaking ? (
        <ellipse cx={headX + 1.5} cy={headY + 4.5} rx="2.4" ry="1.8" fill={accent} />
      ) : !isSleep && (
        <path
          d={`M ${headX - 0.5} ${headY + 4} Q ${headX + 1.8} ${headY + 6} ${headX + 4} ${headY + 4}`}
          fill="none"
          stroke="#B9C2D8"
          strokeWidth="1.3"
          strokeLinecap="round"
        />
      )}

      {/* State micro-indicators */}
      {isThinking && (
        <g fill={accent}>
          <circle className="dot-pulse-1" cx={headX + 12} cy={headY - 9} r="1.8" />
          <circle className="dot-pulse-2" cx={headX + 18} cy={headY - 12} r="1.8" />
          <circle className="dot-pulse-3" cx={headX + 24} cy={headY - 10} r="1.8" />
        </g>
      )}
      {isListening && (
        <g stroke={accent} strokeWidth="1.8" strokeLinecap="round">
          <line className="wave-bar-1" x1={headX - 16} y1={headY - 4} x2={headX - 16} y2={headY + 4} />
          <line className="wave-bar-2" x1={headX - 20} y1={headY - 7} x2={headX - 20} y2={headY + 7} />
          <line className="wave-bar-3" x1={headX - 24} y1={headY - 3} x2={headX - 24} y2={headY + 3} />
        </g>
      )}
      {isAlert && (
        <g>
          <circle cx={headX + 12} cy={headY - 12} r="6" fill={accent} />
          <line x1={headX + 12} y1={headY - 15.5} x2={headX + 12} y2={headY - 11.5} stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx={headX + 12} cy={headY - 9.2} r="1" fill="#fff" />
        </g>
      )}
      {isSleep && (
        <text x={headX + 10} y={headY - 10} fill="#B9C2D8" fontSize="9" fontWeight="700">
          zZ
        </text>
      )}
    </svg>
  )
}

export function PetWidget() {
  const petState = usePetStore((s) => s.state)
  const bubble = usePetStore((s) => s.bubble)
  const unreadText = usePetStore((s) => s.unreadText)
  const workingStep = usePetStore((s) => s.workingStep)
  const edge = usePetStore((s) => s.position.edge)
  const setPetState = usePetStore((s) => s.setState)
  const setPosition = usePetStore((s) => s.setPosition)
  const setQuiet30m = usePetStore((s) => s.setQuiet30m)
  const clearBubble = usePetStore((s) => s.clearBubble)

  const hired = useAppStore((s) => s.hiredPersona)
  const dashboardVisible = useAppStore((s) => s.dashboardVisible)
  const setDashboardVisible = useAppStore((s) => s.setDashboardVisible)
  const setRoute = useAppStore((s) => s.setRoute)
  const interruptStream = useSessionStore((s) => s.interruptStream)

  const [menuOpen, setMenuOpen] = useState(false)
  const [hoverTip, setHoverTip] = useState(false)
  const [pos, setPos] = useState<{ x: number; y: number }>(() => ({
    x: window.innerWidth - 116,
    y: window.innerHeight - 96,
  }))
  const dragRef = useRef<{ active: boolean; moved: boolean; sx: number; sy: number; ox: number; oy: number }>({
    active: false,
    moved: false,
    sx: 0,
    sy: 0,
    ox: 0,
    oy: 0,
  })
  const hoverTimer = useRef<number | null>(null)
  const longPressTimer = useRef<number | null>(null)

  useEffect(() => {
    const syncEdge = () => {
      setPos((cur) => ({
        x: edge === 'left' ? 20 : Math.max(20, window.innerWidth - 116),
        y: Math.min(Math.max(20, cur.y), window.innerHeight - 92),
      }))
    }
    syncEdge()
    window.addEventListener('resize', syncEdge)
    return () => window.removeEventListener('resize', syncEdge)
  }, [edge])

  useEffect(() => {
    if (!menuOpen) return
    const close = () => setMenuOpen(false)
    window.addEventListener('click', close)
    return () => window.removeEventListener('click', close)
  }, [menuOpen])

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    dragRef.current = {
      active: true,
      moved: false,
      sx: e.clientX,
      sy: e.clientY,
      ox: pos.x,
      oy: pos.y,
    }
    longPressTimer.current = window.setTimeout(() => {
      if (!dragRef.current.moved) {
        setQuiet30m()
      }
    }, 600)
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    if (!dragRef.current.active) return
    const dx = e.clientX - dragRef.current.sx
    const dy = e.clientY - dragRef.current.sy
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
      dragRef.current.moved = true
      if (longPressTimer.current) window.clearTimeout(longPressTimer.current)
      setPos({
        x: Math.min(Math.max(12, dragRef.current.ox + dx), window.innerWidth - 108),
        y: Math.min(Math.max(12, dragRef.current.oy + dy), window.innerHeight - 84),
      })
    }
  }

  const onPointerUp = () => {
    if (longPressTimer.current) window.clearTimeout(longPressTimer.current)
    if (!dragRef.current.active) return
    dragRef.current.active = false
    if (dragRef.current.moved) {
      const snapLeft = pos.x + 48 < window.innerWidth / 2
      const nextX = snapLeft ? 20 : window.innerWidth - 116
      setPos((p) => ({ ...p, x: nextX }))
      setPosition({ x: 20, y: window.innerHeight - pos.y - 76, edge: snapLeft ? 'left' : 'right' })
    }
  }

  const handleClick = () => {
    if (dragRef.current.moved) {
      dragRef.current.moved = false
      return
    }
    if (petState === 'speaking' || petState === 'thinking') {
      interruptStream()
      return
    }
    if (petState === 'sleep') {
      setPetState('idle')
      return
    }
    if (petState === 'working') {
      setRoute('tasks')
      return
    }
    setDashboardVisible(!dashboardVisible)
  }

  const isRightSide = pos.x + 48 >= window.innerWidth / 2
  const activeBubble =
    bubble ||
    (hoverTip && unreadText && petState === 'idle'
      ? { id: 'hover_tip', text: unreadText, source: 'memory' as const, expandable: true }
      : null)

  return (
    <div
      className="fixed z-[70] select-none"
      style={{ left: pos.x, top: pos.y }}
      onMouseEnter={() => {
        hoverTimer.current = window.setTimeout(() => setHoverTip(true), 400)
      }}
      onMouseLeave={() => {
        if (hoverTimer.current) window.clearTimeout(hoverTimer.current)
        setHoverTip(false)
      }}
    >
      {/* Floating Source-Tagged Bubble */}
      <AnimatePresence>
        {(activeBubble || petState === 'listening' || petState === 'thinking' || (petState === 'working' && workingStep)) && (
          <motion.div
            initial={{ opacity: 0, y: 8, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 6, scale: 0.96 }}
            transition={{ duration: 0.14, ease: 'easeOut' }}
            className={cn(
              'absolute bottom-[78px] w-[264px] rounded-[16px] border bg-surface/95 p-3 shadow-overlay backdrop-blur-md',
              isRightSide ? 'right-0 rounded-br-[4px]' : 'left-0 rounded-bl-[4px]',
              activeBubble?.isAlert ? 'border-warn/50' : 'border-border-strong',
            )}
          >
            {activeBubble ? (
              <>
                <p className="line-clamp-2 text-[13.5px] leading-snug text-text-1">
                  {activeBubble.text}
                </p>
                <div className="mt-2 flex items-center justify-between gap-2">
                  <SourceBadge source={activeBubble.source} />
                  {activeBubble.expandable && !activeBubble.actions && (
                    <button
                      type="button"
                      onClick={() => {
                        setRoute('conversation')
                        clearBubble()
                      }}
                      className="text-[11px] font-medium text-primary hover:underline"
                    >
                      展开
                    </button>
                  )}
                </div>
                {activeBubble.actions && activeBubble.actions.length > 0 && (
                  <div className="mt-2.5 flex items-center gap-1.5">
                    {activeBubble.actions.map((act) => (
                      <button
                        key={act.label}
                        type="button"
                        onClick={() => {
                          act.onClick()
                          clearBubble()
                        }}
                        className={cn(
                          'flex-1 rounded-lg px-2.5 py-1.5 text-[12px] font-medium transition-opacity hover:opacity-90',
                          act.primary
                            ? 'bg-primary text-white'
                            : 'border border-border bg-surface-2 text-text-2 hover:text-text-1',
                        )}
                      >
                        {act.label}
                      </button>
                    ))}
                  </div>
                )}
              </>
            ) : petState === 'listening' ? (
              <div className="flex items-center gap-2 text-[13px] text-text-2">
                <div className="flex h-4 items-center gap-0.5">
                  <span className="wave-bar-1 h-3 w-0.5 rounded-full bg-primary" />
                  <span className="wave-bar-2 h-4 w-0.5 rounded-full bg-accent" />
                  <span className="wave-bar-3 h-2.5 w-0.5 rounded-full bg-primary" />
                  <span className="wave-bar-4 h-3.5 w-0.5 rounded-full bg-accent" />
                </div>
                <span>倾听中</span>
              </div>
            ) : petState === 'thinking' ? (
              <div className="flex items-center gap-2 text-[13px] text-text-2">
                <span className="flex gap-1">
                  <span className="dot-pulse-1 h-1.5 w-1.5 rounded-full bg-primary" />
                  <span className="dot-pulse-2 h-1.5 w-1.5 rounded-full bg-primary" />
                  <span className="dot-pulse-3 h-1.5 w-1.5 rounded-full bg-primary" />
                </span>
                <span>思考中</span>
              </div>
            ) : (
              <div className="flex items-center justify-between text-[12.5px] text-text-2">
                <span className="truncate">{workingStep || '执行中'}</span>
                <SourceBadge source="local" />
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {/* Cartoon Stick-Figure Sitting at Desk */}
      <button
        type="button"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onClick={handleClick}
        onDoubleClick={() => setPetState('listening')}
        onContextMenu={(e) => {
          e.preventDefault()
          setMenuOpen((v) => !v)
        }}
        title={`${hired?.name || 'Deskstaff'} · ${STATE_LABEL[petState]}`}
        className={cn(
          'relative flex h-[70px] w-[94px] items-center justify-center rounded-[18px] border bg-bg/90 shadow-float backdrop-blur-md transition-[border-color,opacity] duration-150',
          petState === 'alert'
            ? 'border-warn/70 pet-alert'
            : petState === 'listening' || petState === 'speaking'
              ? 'border-primary/70'
              : petState === 'sleep'
                ? 'border-border opacity-55'
                : 'border-border-strong hover:border-accent/60 pet-idle',
        )}
      >
        <StickmanAvatar state={petState} />
      </button>

      {/* Right-click context menu */}
      <AnimatePresence>
        {menuOpen && (
          <motion.div
            initial={{ opacity: 0, y: 6, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 4, scale: 0.96 }}
            transition={{ duration: 0.14 }}
            onClick={(e) => e.stopPropagation()}
            className={cn(
              'absolute bottom-[78px] w-[176px] rounded-[12px] border border-border-strong bg-surface p-1.5 shadow-overlay',
              isRightSide ? 'right-0' : 'left-0',
            )}
          >
            <div className="px-2.5 py-1 text-[10.5px] font-medium text-text-3">
              {hired?.name} · {STATE_LABEL[petState]}
            </div>
            {[
              { label: dashboardVisible ? '收起工作台' : '展开工作台', icon: Maximize2, onClick: () => setDashboardVisible(!dashboardVisible) },
              { label: '安静 30 分钟', icon: Moon, onClick: () => setQuiet30m() },
              { label: '调整性格', icon: SlidersHorizontal, onClick: () => setRoute('personality') },
              { label: '查看记忆', icon: Brain, onClick: () => setRoute('memory') },
              { label: '设置', icon: Settings, onClick: () => setRoute('settings') },
            ].map((item) => {
              const Icon = item.icon
              return (
                <button
                  key={item.label}
                  type="button"
                  onClick={() => {
                    item.onClick()
                    setMenuOpen(false)
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
                >
                  <Icon className="h-3.5 w-3.5 text-text-3" strokeWidth={1.75} />
                  <span>{item.label}</span>
                </button>
              )
            })}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
