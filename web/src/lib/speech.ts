// Track 20 ms windows so the last part of a sentence can be sent before a
// one-second audio block fills. Short pauses inside words keep the turn open.
export class SpeechBoundary {
  private noise = 55
  private voiced = 0
  private quiet = 0

  observe(frame: Int16Array) {
    let power = 0
    for (const sample of frame) power += sample * sample
    const rms = Math.sqrt(power / frame.length)
    if (rms > Math.max(145, this.noise * 3)) {
      this.voiced += 20
      this.quiet = 0
    } else {
      this.noise += 0.035 * (Math.min(rms, 300) - this.noise)
      this.quiet += 20
      if (this.voiced < 160 && this.quiet > 100) this.voiced = 0
    }
  }

  get speaking() {
    // Leave model turn detection enabled if persistent noise trips the threshold.
    return this.voiced >= 60 && this.voiced < 12000 && this.quiet < 280
  }

  endOfPhrase(filled: number) {
    if (this.voiced < 160 || this.quiet < 280 || (filled < 4800 && this.quiet < 440)) return false
    this.voiced = 0
    return true
  }
}
