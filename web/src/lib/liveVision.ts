import type { VisionSource } from './liveUplink'

export type Picture = { source: VisionSource; url: string }

function trackUsable(video: HTMLVideoElement) {
  const track = (video.srcObject as MediaStream | null)?.getVideoTracks?.()[0]
  return !track || (!track.muted && track.readyState !== 'ended' && track.enabled !== false)
}

export function textFollowUp(text: string) {
  return /^(?:请|帮我)?(?:继续(?:写|说|讲|输出|生成)?|接着(?:写|说|讲)|往下写|写完|补全代码|continue)[吧呀啊。！!？?\s]*$/i.test(text.trim())
}

export function wantsScreen(text: string) {
  const target = /屏幕|屏上|桌面上|共享(?:的)?(?:画面|窗口)|截[图屏]|屏[里中]|screen(?:shot)?/i
  if (!target.test(text)) return false
  if (/如何|怎么|怎样/.test(text) && /开启|关闭|设置|修|共享|截[图屏]|录屏/.test(text) && !/谁|图中|画面里/.test(text)) return false
  return /看|读|分析|识别|介绍|描述|显示|有什|写的|内容|谁|哪位|名字|什么|是啥|[上里中]的|what|who|read|look/i.test(text)
}

// The duplex decoder can end a turn silently if it receives both the utterance
// and a second, transcribed copy. Use ASR for routing, never to repeat this question.
export function visualTurn(text: string, transcript: string, source?: VisionSource) {
  const question = text || transcript
  const screen = wantsScreen(question)
  if (screen && (!source || source === 'camera')) return {missing:true, text:''}
  if (!source || (!screen && !/画面|图[上中里]|视频里|摄像头|看一下|看一看|这.{0,5}谁|谁啊|^谁[？?。]?$/.test(question))) return
  const layout = {screen:'当前共享屏幕',camera:'摄像头画面',both:'画面，上半是屏幕，下半是摄像头'}
  const message = '请看' + layout[source] + '，' + text + '请用中文回答。'
  return {missing:false, text:text && message.length <= 512 ? message : text}
}

// The engine accepts one JPEG per push and thumbnails it to 448 x 448.
// Stack the two full, uncropped views so neither source masks the other.
export function composeVision(canvas: HTMLCanvasElement, camera: HTMLVideoElement | null,
  screen: HTMLVideoElement | null, live: boolean, constrained: boolean): Picture | undefined {
  const videos = [screen, camera].filter((v): v is HTMLVideoElement =>
    !!v && v.readyState >= 2 && v.videoWidth > 0 && v.videoHeight > 0 &&
    trackUsable(v))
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
