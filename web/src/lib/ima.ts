// MiniCPM continuous mode uses independent IMA ADPCM blocks, high nibble first.
// Both ends reset predictor and index to zero at every message boundary.
const steps = [
  7,8,9,10,11,12,13,14,16,17,19,21,23,25,28,31,34,37,41,45,50,55,60,66,
  73,80,88,97,107,118,130,143,157,173,190,209,230,253,279,307,337,371,408,449,494,
  544,598,658,724,796,876,963,1060,1166,1282,1411,1552,1707,1878,2066,2272,2499,
  2749,3024,3327,3660,4026,4428,4871,5358,5894,6484,7132,7845,8630,9493,10442,11487,
  12635,13899,15289,16818,18500,20350,22385,24623,27086,29794,32767,
]
const moves = [-1,-1,-1,-1,2,4,6,8]

class Block {
  sample = 0
  index = 0
  apply(code: number) {
    const step = steps[this.index]
    const delta = (step >> 3) + (code & 4 ? step : 0) +
      (code & 2 ? step >> 1 : 0) + (code & 1 ? step >> 2 : 0)
    this.sample = Math.max(-32768, Math.min(32767, this.sample + (code & 8 ? -delta : delta)))
    this.index = Math.max(0, Math.min(88, this.index + moves[code & 7]))
    return this.sample
  }
}

export function encodeIma(pcm: Int16Array) {
  if (pcm.length % 2) throw new Error('IMA 需要偶数个采样点')
  const block = new Block()
  const packed = new Uint8Array(pcm.length / 2)
  for (let i = 0; i < pcm.length; i++) {
    let diff = pcm[i] - block.sample
    let code = diff < 0 ? 8 : 0
    diff = Math.abs(diff)
    let step = steps[block.index]
    for (let bit = 4; bit; bit >>= 1, step >>= 1) {
      if (diff >= step) {
        code |= bit
        diff -= step
      }
    }
    block.apply(code)
    packed[i >> 1] |= i % 2 ? code : code << 4
  }
  return packed
}

export function decodeIma(packed: Uint8Array) {
  const block = new Block()
  const pcm = new Int16Array(packed.length * 2)
  for (let i = 0; i < packed.length; i++) {
    pcm[2*i] = block.apply(packed[i] >> 4)
    pcm[2*i+1] = block.apply(packed[i] & 15)
  }
  return pcm
}
