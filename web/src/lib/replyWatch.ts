// Transport ACKs are not answers. Only follow an explicit user turn, and never
// carry an overdue ASR result across speech, a profile change or a disconnect.
export class ReplyWatch {
  private serial = 0
  private pending?: {
    id: number; profile?: string; question: string; sent?: number
    acknowledged: boolean; listens: number; attempted: boolean; emptyEnd: boolean
  }

  get active() { return !!this.pending }
  cancel() { this.pending = undefined }

  begin(profile: string | undefined, question = '') {
    const id = ++this.serial
    this.pending = {id, profile, question, acknowledged:false, listens:0, attempted:false, emptyEnd:false}
    return id
  }

  transcript(id: number, value: string) {
    const turn = this.pending
    if (turn?.id === id && !turn.question) turn.question = value.trim()
  }

  sent(id: number, now: number) {
    if (this.pending?.id === id) this.pending.sent = now
  }

  ack(id: number | undefined, text: string | undefined, listen: boolean, end: boolean) {
    const turn = this.pending
    if (!turn || turn.sent === undefined) return
    if (id === turn.id) turn.acknowledged = true
    if (!turn.acknowledged) return
    if (text?.trim()) return this.cancel()
    if (listen) turn.listens++
    else turn.listens = 0
    if (end) turn.emptyEnd = true
  }

  poll(now: number, profile: string | undefined) {
    const turn = this.pending
    if (!turn) return
    if (turn.profile !== profile) return this.cancel()
    if (turn.sent === undefined || !turn.acknowledged) return
    const elapsed = now - turn.sent
    if (elapsed > 6000) {
      this.cancel()
      return {failed:true} as const
    }
    if (!turn.emptyEnd && (turn.listens < 2 || elapsed < 1600)) return
    if (turn.attempted) {
      this.cancel()
      return {failed:true} as const
    }
    if (!turn.question) return
    turn.attempted = true
    turn.acknowledged = turn.emptyEnd = false
    turn.listens = 0
    turn.sent = undefined
    return {failed:false, id:turn.id, text:turn.question} as const
  }
}
