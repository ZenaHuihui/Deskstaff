// Each MiniCPM duplex push produces at most one second of speech. Pace
// continuation pushes against the Web Audio clock, not the microphone clock.
export class SpeechPlayout {
  active = false
  until = 0

  observe(listen: boolean, end: boolean) {
    this.active = !listen && !end
  }

  schedule(now: number, duration: number) {
    // Start a new clip with a small jitter buffer. Keep adjacent clips
    // sample-contiguous even when there are only a few milliseconds left.
    const start = this.until > now ? this.until : now + 0.14
    this.until = start + duration
    return start
  }

  needsAudio(now: number, inflight: number) {
    // Include outstanding pushes in the budget. Leave the second slot
    // free for a user interruption except when the buffer is almost empty.
    return this.active && inflight < 2 && Math.max(0, this.until - now) + inflight < 1.45
  }
}
