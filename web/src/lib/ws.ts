import type { WsEvent } from '../types'

type Listener = (event: WsEvent) => void

/**
 * Singleton WebSocket client aligned with docs/frontend-design.md §7.1 / §7.3.
 * Backoff schedule: 200ms -> 400ms -> 800ms -> 1600ms -> 3200ms (max 5 attempts).
 * Exposes emitLocal() so Mock / Demo scripts drive the exact same event bus as live backend.
 */
class DeskstaffWS {
  private socket: WebSocket | null = null
  private listeners = new Set<Listener>()
  private statusListeners = new Set<(connected: boolean) => void>()
  private attempts = 0
  private readonly maxAttempts = 5
  private reconnectTimer: number | null = null
  private intentionalClose = false
  public connected = false

  onEvent(fn: Listener): () => void {
    this.listeners.add(fn)
    return () => this.listeners.delete(fn)
  }

  onStatus(fn: (connected: boolean) => void): () => void {
    this.statusListeners.add(fn)
    return () => this.statusListeners.delete(fn)
  }

  private setConnected(val: boolean) {
    if (this.connected === val) return
    this.connected = val
    this.statusListeners.forEach((fn) => fn(val))
  }

  emitLocal(event: WsEvent) {
    this.listeners.forEach((fn) => fn(event))
  }

  connect(url?: string) {
    if (this.socket && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)) {
      return
    }
    this.intentionalClose = false
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const wsUrl = url || `${protocol}://${window.location.host}/ws`

    try {
      const ws = new WebSocket(wsUrl)
      this.socket = ws

      ws.onopen = () => {
        const wasRetry = this.attempts > 0
        this.attempts = 0
        this.setConnected(true)
        if (wasRetry) {
          this.emitLocal({ type: 'proactive.suggest', text: '刚才断开了，已重新连接。', value: 1, budget_left: 3 })
        }
      }

      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data) as WsEvent
          if (parsed && parsed.type) {
            this.listeners.forEach((fn) => fn(parsed))
          }
        } catch {
          // ignore malformed payload
        }
      }

      ws.onerror = () => {
        // close event will handle reconnect
      }

      ws.onclose = () => {
        this.socket = null
        this.setConnected(false)
        if (this.intentionalClose) return
        if (this.attempts < this.maxAttempts) {
          const delay = Math.min(200 * Math.pow(2, this.attempts), 3200)
          this.attempts += 1
          this.reconnectTimer = window.setTimeout(() => this.connect(wsUrl), delay)
        }
      }
    } catch {
      this.setConnected(false)
    }
  }

  send(payload: Record<string, unknown>): boolean {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(payload))
      return true
    }
    return false
  }

  disconnect() {
    this.intentionalClose = true
    if (this.reconnectTimer) {
      window.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    this.socket?.close()
    this.socket = null
    this.setConnected(false)
  }
}

export const wsClient = new DeskstaffWS()
