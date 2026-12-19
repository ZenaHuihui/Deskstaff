/** Pure Web Audio API synth sound engine (zero external audio files) */
class SoundEngine {
  private ctx: AudioContext | null = null
  public enabled = true

  private ensure(): AudioContext | null {
    if (!this.enabled) return null
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      if (AudioCtx) this.ctx = new AudioCtx()
    }
    if (this.ctx && this.ctx.state === 'suspended') {
      this.ctx.resume().catch(() => {})
    }
    return this.ctx
  }

  private beep(freq: number, duration: number, type: OscillatorType = 'sine', gainVal = 0.055, delay = 0) {
    const c = this.ensure()
    if (!c) return
    const now = c.currentTime + delay
    const osc = c.createOscillator()
    const gain = c.createGain()
    osc.type = type
    osc.frequency.setValueAtTime(freq, now)
    gain.gain.setValueAtTime(0.0001, now)
    gain.gain.exponentialRampToValueAtTime(gainVal, now + 0.014)
    gain.gain.exponentialRampToValueAtTime(0.0001, now + duration)
    osc.connect(gain)
    gain.connect(c.destination)
    osc.start(now)
    osc.stop(now + duration + 0.02)
  }

  toggle(): boolean {
    this.enabled = !this.enabled
    return this.enabled
  }

  playBroadcast() {
    this.beep(523.25, 0.14, 'sine', 0.05, 0)
    this.beep(659.25, 0.16, 'sine', 0.05, 0.08)
    this.beep(880, 0.22, 'triangle', 0.05, 0.16)
  }

  playDu(idx: number) {
    const base = 540 + (idx % 6) * 48
    this.beep(base, 0.08, 'triangle', 0.055, 0)
  }

  playTrash() {
    const c = this.ensure()
    if (!c) return
    const now = c.currentTime
    const osc = c.createOscillator()
    const gain = c.createGain()
    osc.type = 'sawtooth'
    osc.frequency.setValueAtTime(320, now)
    osc.frequency.exponentialRampToValueAtTime(92, now + 0.2)
    gain.gain.setValueAtTime(0.045, now)
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.22)
    osc.connect(gain)
    gain.connect(c.destination)
    osc.start(now)
    osc.stop(now + 0.24)
    this.beep(110, 0.1, 'sine', 0.08, 0.18)
  }

  playAccept() {
    this.beep(587.33, 0.1, 'sine', 0.055, 0)
    this.beep(880, 0.18, 'sine', 0.06, 0.08)
  }

  playHire() {
    this.beep(523.25, 0.13, 'triangle', 0.06, 0)
    this.beep(659.25, 0.13, 'triangle', 0.06, 0.09)
    this.beep(783.99, 0.15, 'triangle', 0.06, 0.18)
    this.beep(1046.5, 0.3, 'sine', 0.075, 0.27)
  }

  playInterrupt() {
    this.beep(420, 0.06, 'sine', 0.04, 0)
  }
}

export const soundFX = new SoundEngine()
