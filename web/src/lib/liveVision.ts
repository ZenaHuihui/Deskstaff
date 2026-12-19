import type { VisionSource } from './liveUplink'

export type Picture = { source: VisionSource; url: string }

// The engine accepts one JPEG per push and thumbnails it to 448 x 448.
// Stack the two full, uncropped views so neither source masks the other.
export function composeVision(canvas: HTMLCanvasElement, camera: HTMLVideoElement | null,
  screen: HTMLVideoElement | null, live: boolean, constrained: boolean): Picture | undefined {
  const videos = [screen, camera].filter((v): v is HTMLVideoElement =>
    !!v && v.readyState >= 2 && v.videoWidth > 0 && v.videoHeight > 0 &&
    !(v.srcObject as MediaStream | null)?.getVideoTracks?.()[0]?.muted)
  if (!videos.length) return
  const both = videos.length === 2
  const source = both ? 'both' : videos[0] === camera ? 'camera' : 'screen'
  const size = live ? (constrained ? 320 : 448) : 1120
  const first = videos[0]
  const scale = Math.min(1, size / Math.max(first.videoWidth, first.videoHeight))
  const w = both ? size : Math.round(first.videoWidth * scale)
  const h = both ? size : Math.round(first.videoHeight * scale)
  if (canvas.width !== w) canvas.width = w
  if (canvas.height !== h) canvas.height = h
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.fillStyle = '#121212'
  ctx.fillRect(0,0,w,h)
  const row = h / videos.length
  videos.forEach((v,index)=>{
    const ratio = Math.min(w/v.videoWidth,row/v.videoHeight)
    const width = v.videoWidth * ratio
    const height = v.videoHeight * ratio
    ctx.drawImage(v,(w-width)/2,index*row+(row-height)/2,width,height)
  })
  let url = canvas.toDataURL('image/jpeg',live ? (constrained ? .45 : .66) : .78)
  if (live && url.length > (constrained ? 17000 : 37000)) url = canvas.toDataURL('image/jpeg',constrained ? .28 : .42)
  return {source,url}
}
