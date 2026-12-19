// Time alone can trigger one check-in. Only a new user turn rearms it.
export class IdleGate {
  private last = 0
  private prompted = false
  revision = 0

  activity(now: number, userTurn = false) {
    this.last = now
    this.revision++
    if (userTurn) this.prompted = false
  }

  due(now: number, seconds: number) {
    return !this.prompted && now - this.last >= seconds * 1000
  }

  claim(now: number) {
    this.prompted = true
    this.last = now
    return this.revision
  }
}

export function quietTime(clock: string, start: string, end: string) {
  if (!start || !end || start === end) return false
  return start < end ? clock >= start && clock < end : clock >= start || clock < end
}

export const idle = new IdleGate()
