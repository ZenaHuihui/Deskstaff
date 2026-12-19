import { create } from 'zustand'
import type { PetBubble, PetState, SourceKind } from '../types'
import { uid } from '../lib/utils'

interface PetStoreState {
  state: PetState
  bubble: PetBubble | null
  unreadText: string | null
  position: { x: number; y: number; edge: 'left' | 'right' | 'none' }
  workingStep: string | null
  quietUntil: number | null

  setState: (state: PetState, step?: string | null) => void
  showBubble: (opts: {
    text: string
    source: SourceKind
    isAlert?: boolean
    actions?: PetBubble['actions']
    expandable?: boolean
    autoDismiss?: boolean
  }) => void
  clearBubble: () => void
  setPosition: (pos: { x: number; y: number; edge: 'left' | 'right' | 'none' }) => void
  setQuiet30m: () => void
  interruptToListening: () => void
}

let bubbleTimer: number | null = null

const loadPetPos = (): { x: number; y: number; edge: 'left' | 'right' | 'none' } => {
  try {
    const raw = localStorage.getItem('deskstaff_pet_pos')
    if (raw) return JSON.parse(raw)
  } catch {
    // ignore
  }
  return { x: 24, y: 24, edge: 'right' }
}

function sendSystemNotification(text: string) {
  if (typeof window === 'undefined' || !('Notification' in window)) return
  if (document.visibilityState !== 'hidden') return
  if (Notification.permission !== 'granted') return
  try {
    const n = new Notification('Deskstaff', {
      body: text,
      silent: false,
    })
    n.onclick = () => {
      window.focus()
      n.close()
    }
  } catch {
    // ignore browser notification failures
  }
}

export const usePetStore = create<PetStoreState>((set, get) => ({
  state: 'idle',
  bubble: null,
  unreadText: '《Q4 产品方案》第 6–7 页待定维度，要继续吗？',
  position: loadPetPos(),
  workingStep: null,
  quietUntil: null,

  setState: (state, step = null) =>
    set({ state, workingStep: step !== undefined ? step : get().workingStep }),

  showBubble: ({ text, source, isAlert = false, actions, expandable = false, autoDismiss = true }) => {
    if (bubbleTimer) {
      window.clearTimeout(bubbleTimer)
      bubbleTimer = null
    }
    const bubble: PetBubble = {
      id: uid('bub'),
      text,
      source,
      isAlert,
      actions,
      expandable: expandable || text.length > 40,
    }
    set({ bubble, unreadText: text })
    sendSystemNotification(text)

    // Per design doc §3.3: max(2.5s, chars * 0.12s); alert never auto-dismisses
    if (autoDismiss && !isAlert) {
      const duration = Math.max(2500, text.length * 120)
      bubbleTimer = window.setTimeout(() => {
        if (get().bubble?.id === bubble.id) {
          set({ bubble: null })
        }
      }, duration)
    }
  },

  clearBubble: () => {
    if (bubbleTimer) {
      window.clearTimeout(bubbleTimer)
      bubbleTimer = null
    }
    set({ bubble: null })
  },

  setPosition: (position) => {
    try {
      localStorage.setItem('deskstaff_pet_pos', JSON.stringify(position))
    } catch {
      // ignore
    }
    set({ position })
  },

  setQuiet30m: () => {
    set({ quietUntil: Date.now() + 30 * 60 * 1000, state: 'sleep', bubble: null })
  },

  // Per design doc §2.4 / §3.2: interrupt ≤ 120ms, immediate state flip
  interruptToListening: () => {
    if (bubbleTimer) {
      window.clearTimeout(bubbleTimer)
      bubbleTimer = null
    }
    set({ state: 'listening', bubble: null })
  },
}))
