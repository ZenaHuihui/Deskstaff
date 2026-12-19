// MiniCPM acknowledges one push at a time, in order. A pending memory lookup
// is local work and must not consume a slot in the model's receive window.
export type VisionSource = 'camera' | 'screen' | 'both'
export interface Block {
  replyId?: number
  speech: boolean
  final: boolean
  ready: boolean
  deadline: number
  audio: Record<string, unknown>
  text: string
  generation?: string
  facts?: string[]
  transcript?: string
  screenAtEnd?: string
  screenTrack?: MediaStreamTrack
  screenshot?: string
}
export interface Receipt {
  replyId?: number
  source?: VisionSource
  bytes: number
  sent: number
}

export class LiveUplink {
  private waiting: Block[] = []
  private sent: Receipt[] = []
  private slow = false
  private blockedSince: number | null = null
  get queued() { return this.waiting.length }
  get inflight() { return this.sent.length }

  add(block: Block) {
    // A normal quiet block is still useful for turn generation. When behind,
    // keep only the newest one, and give actual speech priority over it.
    this.waiting = this.waiting.filter(b => b.speech || b.final)
    if (!block.speech && !block.final && this.waiting.length >= 2) return true
    this.waiting.push(block)
    if (this.waiting.length <= 4) return true
    const oldest = this.waiting.findIndex(b => !b.final)
    this.waiting.splice(Math.max(0, oldest), 1)
    return false
  }

  next(now: number, buffered: number) {
    const first = this.waiting[0]
    if (first && buffered > 64000) this.blockedSince ??= now
    else this.blockedSince = null
    if (!first || this.inflight >= 2 || this.blockedSince !== null) return
    if (!first.ready && now < first.deadline && this.queued < 3) return
    return this.waiting.shift()
  }

  constrained(now: number, buffered: number) {
    return this.slow || buffered > 12000 || this.queued > 0 ||
      (this.inflight > 0 && now - this.sent[0].sent > 900)
  }

  stalled(now: number) {
    return (this.inflight > 0 && now - this.sent[0].sent > 10000) ||
      (this.blockedSince !== null && now - this.blockedSince > 10000)
  }

  track(receipt: Receipt) { this.sent.push(receipt) }

  ack(now: number) {
    const receipt = this.sent.shift()
    if (receipt) this.slow = now - receipt.sent > (this.slow ? 800 : 1100)
    return receipt
  }

  discardWaiting() { this.waiting = []; this.blockedSince = null }
}
