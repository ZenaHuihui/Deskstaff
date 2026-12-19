import {idle, quietTime} from './idle'
import {api} from './api'
import {perceptionManager} from './perception'
import {useAppStore} from '../stores/appStore'
import {usePerceptionStore} from '../stores/perceptionStore'
import {useSessionStore} from '../stores/sessionStore'
import {usePetStore} from '../stores/petStore'

function allowed() {
  const app=useAppStore.getState()
  const media=usePerceptionStore.getState()
  const chat=useSessionStore.getState()
  if (!app.health.ok || !app.profile || app.stage!=='ready' || app.prefs.proactiveEnabled===false ||
      document.hidden || app.dnd || chat.streaming || media.pausedAll || app.commandOpen ||
      quietTime(new Date().toTimeString().slice(0,5),app.prefs.dndStart,app.prefs.dndEnd)) return false
  if (document.querySelector<HTMLTextAreaElement>('textarea')?.value.trim()) return false
  if (media.mic.active) return media.wsConnected && perceptionManager.canInitiate()
  return app.route==='conversation' && app.dashboardVisible && document.hasFocus()
}

export function startProactive() {
  let stopped=false
  let running=false
  const touch=()=>idle.activity(Date.now())
  touch()
  const events = ['keydown','input','pointerdown','visibilitychange'] as const
  for (const name of events) document.addEventListener(name,touch,true)
  const unsubscribe = useSessionStore.subscribe((s,prev)=>{
    if (s.messages===prev.messages) return
    const latest=s.messages[s.messages.length-1]
    if (latest) idle.activity(Date.now(),latest.role==='user' && latest.id!==prev.messages[prev.messages.length-1]?.id)
  })
  async function check() {
    if (running || stopped) return
    const app=useAppStore.getState()
    const now=Date.now()
    if (!allowed()) return touch()
    if (!idle.due(now,app.prefs.proactiveSeconds ?? 90) || !app.profile) return
    if (usePerceptionStore.getState().mic.active) {
      if (perceptionManager.initiate()) idle.claim(now)
      return
    }
    const generation=app.profile.generation
    const revision=idle.revision
    const current=()=>!stopped && idle.revision===revision && allowed() &&
      !usePerceptionStore.getState().mic.active && generation===useAppStore.getState().profile?.generation
    running=true
    try {
      // A different tab or device may own the one MiniCPM worker.
      const metrics = await api.getInferenceMetrics()
      if (!current()) return
      if (!metrics?.ok || metrics.active) return touch()
      idle.claim(Date.now())
      const draft=await api.proactive(generation)
      if (!draft?.ticket || !current()) return
      const result=await api.proactive(generation,draft.ticket)
      if (!result?.reply || !current()) return
      const chat=useSessionStore.getState()
      chat.appendMessage({role:'assistant',content:result.reply,source:'local',where:'local'})
      useSessionStore.setState({lastInference:'主动对话 · 向量注入 '+(result.inference?.injection_steps ?? 0)+' 次'})
      usePetStore.getState().showBubble({text:result.reply.slice(0,64),source:'local'})
    } finally {running=false}
  }
  const timer=window.setInterval(check,1000)
  return ()=>{
    stopped=true
    window.clearInterval(timer)
    unsubscribe()
    for (const name of events) document.removeEventListener(name,touch,true)
  }
}
