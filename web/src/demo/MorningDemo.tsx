import { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  ArrowLeft,
  ArrowRight,
  Clapperboard,
  Maximize2,
  Pause,
  Play,
  RotateCcw,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { Scene } from './Scenes'
import { beats, length, lines, scenes, stamp } from './script'
import './morning.css'

export default function MorningDemo() {
  const [nick, name] = useState('哥们')
  const [t, update] = useState(0)
  const [pick, choose] = useState(1)
  const [running, play] = useState(false)
  const [cover, show] = useState(true)
  const [controls, toggle] = useState(true)
  const [voice, audible] = useState(true)
  const [recording, record] = useState(false)
  const [error, warn] = useState('')
  const [scale, resize] = useState(1)
  const clock = useRef(0),
    base = useRef(0)
  const recorder = useRef<MediaRecorder | null>(null)
  const lastSpeech = useRef(-1)
  function stopAudio() {
    window.speechSynthesis?.cancel()
  }
  function jump(time: number, go = running) {
    stopAudio()
    show(false)
    lastSpeech.current = -1
    clock.current = Math.max(0, Math.min(time, length))
    base.current = performance.now() - clock.current * 1000
    update(clock.current)
    play(go && time < length)
  }
  function run() {
    toggle(false)
    jump(0, true)
  }
  function step(direction: number) {
    const next =
      direction > 0
        ? beats.find((b) => b > clock.current + 0.05)
        : [...beats].reverse().find((b) => b < clock.current - 0.05)
    jump(next ?? (direction > 0 ? length : 0), false)
  }
  function stopRecording() {
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }
  async function capture() {
    warn('')
    let stream: MediaStream | undefined
    try {
      if (!navigator.mediaDevices?.getDisplayMedia || !window.MediaRecorder)
        throw Error('请用桌面版 Chrome 或系统录屏工具')
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: 30 },
        audio: true,
        preferCurrentTab: true,
      } as DisplayMediaStreamOptions)
      if (stream.getVideoTracks()[0].getSettings().displaySurface !== 'browser')
        throw Error('为避免录入桌面，请选择当前浏览器标签页')
      const mime = [
        'video/mp4;codecs=avc1.42E01E,mp4a.40.2',
        'video/webm;codecs=vp9,opus',
        'video/webm',
      ].find((m) => MediaRecorder.isTypeSupported(m))
      const r = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 7500000 })
      const parts: Blob[] = []
      recorder.current = r
      r.ondataavailable = (e) => {
        if (e.data.size) parts.push(e.data)
      }
      r.onstop = () => {
        stream?.getTracks().forEach((tr) => tr.stop())
        record(false)
        play(false)
        stopAudio()
        toggle(true)
        if (!parts.length) {
          warn('录制没有输出，请使用系统录屏工具')
          return
        }
        const blob = new Blob(parts, { type: r.mimeType })
        const link = document.createElement('a')
        link.href = URL.createObjectURL(blob)
        link.download = 'Deskstaff-早间开工.' + (r.mimeType.includes('mp4') ? 'mp4' : 'webm')
        link.click()
        window.setTimeout(() => URL.revokeObjectURL(link.href), 30000)
      }
      stream.getVideoTracks()[0].onended = () => {
        if (r.state === 'recording') r.stop()
      }
      r.start(1000)
      record(true)
      run()
    } catch (e) {
      stream?.getTracks().forEach((tr) => tr.stop())
      warn(e instanceof Error ? e.message : '已取消录制')
    }
  }
  useEffect(() => {
    const fit = () => resize(Math.min(innerWidth / 1440, innerHeight / 810))
    fit()
    window.addEventListener('resize', fit)
    document.title = 'Deskstaff · 早间开工'
    const draw = (e: Event) => {
      const sec = (e as CustomEvent<number>).detail
      if (!Number.isFinite(sec)) return
      flushSync(() => {
        audible(false)
        toggle(false)
        jump(sec, false)
      })
    }
    window.addEventListener('deskstaff:frame', draw)
    return () => {
      window.removeEventListener('resize', fit)
      window.removeEventListener('deskstaff:frame', draw)
      stopAudio()
      stopRecording()
    }
  }, [])
  useEffect(() => {
    if (!running) return
    let id = 0
    const tick = (now: number) => {
      const time = Math.min(length, Math.max(0, (now - base.current) / 1000))
      clock.current = time
      update(time)
      if (voice && window.speechSynthesis) {
        const index = lines.findIndex(([start, finish]) => time >= start && time < finish)
        if (index >= 0 && index !== lastSpeech.current) {
          const [a, b, content] = lines[index]
          lastSpeech.current = index
          const local = window.speechSynthesis
            .getVoices()
            .filter((v) => v.localService && /^zh[-_]CN/i.test(v.lang))
          if (local.length) {
            stopAudio()
            const u = new SpeechSynthesisUtterance(
              content
                .replace('哥们', () => nick.trim() || '哥们')
                .slice(Math.floor((content.length * (time - a)) / (b - a))),
            )
            u.lang = 'zh-CN'
            u.voice = local[[2, 5, 8].includes(index) ? 1 % local.length : 0]
            u.rate = 1.24
            u.pitch = [2, 5, 8].includes(index) ? 0.89 : 1
            window.speechSynthesis.speak(u)
          }
        }
      }
      if (time < length) id = requestAnimationFrame(tick)
      else {
        play(false)
        stopAudio()
        if (recorder.current?.state === 'recording') stopRecording()
        else toggle(true)
      }
    }
    id = requestAnimationFrame(tick)
    return () => {
      cancelAnimationFrame(id)
    }
  }, [running, voice, nick])
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return
      if (e.key !== 'Escape' && (e.target as HTMLElement)?.matches('input,select,textarea')) return
      if (['Space', 'ArrowRight', 'ArrowLeft', 'Escape', 'KeyH', 'KeyR', 'KeyI', 'KeyF'].includes(e.code))
        e.preventDefault()
      switch (e.code) {
        case 'Space':
          jump(clock.current === length ? 0 : clock.current, !running)
          break
        case 'ArrowRight':
          step(1)
          break
        case 'ArrowLeft':
          step(-1)
          break
        case 'KeyH':
          toggle(!controls)
          break
        case 'KeyR':
          run()
          break
        case 'KeyI':
          jump(21.68, true)
          break
        case 'KeyF':
          void fullscreen()
          break
        case 'Escape':
          stopRecording()
          stopAudio()
          play(false)
          toggle(true)
          show(true)
          break
        default:
          if (/^[0-5]$/.test(e.key)) jump(scenes[+e.key][0])
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await document.documentElement.requestFullscreen()
    } catch {
      warn('请用浏览器的全屏快捷键')
    }
  }
  const scene = scenes.filter(([a]) => a <= t).length - 1
  return (
    <div className="md-root">
      <div className="md-stage" style={{ transform: 'translate(-50%,-50%) scale(' + scale + ')' }}>
        <div className="md-grid" />
        <header>
          <button
            className="md-brand"
            onClick={() => {
              stopRecording()
              toggle(true)
              play(false)
              stopAudio()
              show(true)
            }}
          >
            <i />
            Deskstaff
          </button>
          <span className="md-sub">桌面私人秘书</span>
          <div className="md-headright">
            <span>情景演示</span>
            <b>
              {scene === 0
                ? '入职日'
                : t < 29.4
                  ? '09:00'
                  : '09:' +
                    String(8 + Math.floor(7 * Math.min(1, Math.max(0, (t - 29.7) / 3)))).padStart(2, '0')}
            </b>
          </div>
        </header>
        {!cover && <Scene t={t} pick={pick} choose={choose} jump={jump} nick={nick} name={name} />}
        {cover ? (
          <div className="md-cover">
            <div className="md-cover-icon">
              <Clapperboard size={40} />
            </div>
            <span className="md-kicker">DESKSTAFF　 /　 01:06</span>
            <h1>早间开工</h1>
            <p>从第一份简历，到第一场协作。</p>
            <div className="md-actions">
              <button className="md-button" onClick={run}>
                <Play size={18} />
                自动演示
              </button>
              <button
                className="md-outline"
                onClick={() => {
                  jump(2.65, false)
                  toggle(true)
                }}
              >
                逐步演示
              </button>
              <button className="md-outline" onClick={capture}>
                <i className="md-dot" />
                录制当前标签页
              </button>
              <button className="md-outline" onClick={() => audible(!voice)}>
                {voice ? <Volume2 size={18} /> : <VolumeX size={18} />} {voice ? '本机配音' : '静音'}
              </button>
            </div>
            <p className="md-help">
              空格 暂停 / 继续　 ·　 ← → 逐步　 ·　 0–5 跳幕　 ·　 I 打断　 ·　 H 控件　 ·　 F 全屏　 ·　 Esc
              返回
            </p>
            <small>
              使用预设场景，不写正式数据。录制请选择当前标签页并勾选音频。配音取决于本机中文语音，录制不会开启麦克风。
            </small>
            {error && <p className="md-error">{error}</p>}
            <a href={import.meta.env.BASE_URL}>返回工作台</a>
          </div>
        ) : (
          <footer>
            <div className="md-chapters">
              {scenes.map(([time, title], i) => (
                <button
                  key={title}
                  className={i === scene ? 'here' : i < scene ? 'past' : ''}
                  onClick={() => jump(time)}
                >
                  <b>{i === 0 ? '序' : '0' + i}</b> {title}
                </button>
              ))}
            </div>
            <div className="md-track">
              <div style={{ width: (t / length) * 100 + '%' }} />
            </div>
            <button className="md-time" onClick={() => toggle(!controls)}>
              {stamp(t)}　/　01:06
            </button>
          </footer>
        )}
        {!cover && controls && (
          <div className="md-controls">
            <button title="从头播放" onClick={run}>
              <RotateCcw />
            </button>
            <button title="上一步" onClick={() => step(-1)}>
              <ArrowLeft />
            </button>
            <button title="暂停或继续" onClick={() => jump(t === length ? 0 : t, !running)}>
              {running ? <Pause /> : <Play />}
            </button>
            <button title="下一步" onClick={() => step(1)}>
              <ArrowRight />
            </button>
            <button title="全屏" onClick={fullscreen}>
              <Maximize2 />
            </button>
            {recording && <button onClick={stopRecording}>保存录制</button>}
            <button title="隐藏控件" onClick={() => toggle(false)}>
              <X />
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
