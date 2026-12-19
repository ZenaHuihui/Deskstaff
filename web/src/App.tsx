import { startProactive } from './lib/proactive'
import { useEffect, useState } from 'react'
import { AnimatePresence, motion, MotionConfig } from 'framer-motion'
import { useAppStore } from './stores/appStore'
import { useSessionStore } from './stores/sessionStore'
import { usePetStore } from './stores/petStore'
import { useMemoryStore } from './stores/memoryStore'
import { useTasksStore } from './stores/tasksStore'
import { usePrivacyStore } from './stores/privacyStore'
import { perceptionManager } from './lib/perception'
import { OnboardingFlow } from './components/onboarding/OnboardingFlow'
import { Sidebar } from './components/layout/Sidebar'
import { TopBar } from './components/layout/TopBar'
import { CommandPalette } from './components/layout/CommandPalette'
import { PetWidget } from './components/pet/PetWidget'
import { ToastStack } from './components/shared/ToastStack'
import { HomePage } from './pages/HomePage'
import { ConversationPage } from './pages/ConversationPage'
import { PersonalityPage } from './pages/PersonalityPage'
import { MemoryPage } from './pages/MemoryPage'
import { TasksPage } from './pages/TasksPage'
import { PrivacyPage } from './pages/PrivacyPage'
import { InferencePage } from './pages/InferencePage'
import { SettingsPage } from './pages/SettingsPage'

export default function App() {
  const stage = useAppStore((s) => s.stage)
  const route = useAppStore((s) => s.route)
  const hiredPersona = useAppStore((s) => s.hiredPersona)
  const dashboardVisible = useAppStore((s) => s.dashboardVisible)
  const setDashboardVisible = useAppStore((s) => s.setDashboardVisible)
  const setCommandOpen = useAppStore((s) => s.setCommandOpen)
  const commandOpen = useAppStore((s) => s.commandOpen)
  const setRoute = useAppStore((s) => s.setRoute)
  const refreshHealth = useAppStore((s) => s.refreshHealth)
  const pushToast = useAppStore((s) => s.pushToast)

  const hydrateSession = useSessionStore((s) => s.hydrate)
  const interruptStream = useSessionStore((s) => s.interruptStream)
  const refreshMetrics = useAppStore((s) => s.refreshMetrics)
  const hydrateBootstrap = useAppStore((s) => s.hydrateBootstrap)

  useEffect(startProactive, [])
  const [connection, setConnection] = useState(0)
  const health = useAppStore(s => s.health)
  useEffect(() => {
    void hydrateBootstrap()
    let stopped = false
    let pending = false
    let timer = 0
    async function probe() {
      if (pending || stopped) return
      pending = true
      window.clearTimeout(timer)
      const previous = useAppStore.getState().health
      await refreshHealth()
      if (stopped) return
      pending = false
      const live = useAppStore.getState().health.ok
      if (live && !previous.ok && previous.model !== '检查模型中') {
        void hydrateBootstrap()
      }
      timer = window.setTimeout(probe, live ? 15000 : 4000)
    }
    const visible = () => { if (!document.hidden) void probe() }
    void probe()
    window.addEventListener('online', probe)
    document.addEventListener('visibilitychange', visible)
    return () => {
      stopped = true
      window.clearTimeout(timer)
      window.removeEventListener('online', probe)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [hydrateBootstrap, refreshHealth])

  // Chief events carry task and memory notifications. Chat streams are private to each request.
  useEffect(() => {
    if (stage !== 'ready' || !health.ok) return

    // Fire parallel non-blocking backend syncs
    refreshMetrics()
    useTasksStore.getState().hydrate()
    useMemoryStore.getState().hydrate()
    usePrivacyStore.getState().hydrate()

    if (hiredPersona && !useSessionStore.getState().streaming) {
      if (!useSessionStore.getState().messages.length) void hydrateSession(hiredPersona)
      usePetStore.getState().setPosition({
        x: usePetStore.getState().position.x,
        y: usePetStore.getState().position.y,
        edge: useAppStore.getState().prefs.petEdge,
      })

    }

    const events = new EventSource(import.meta.env.BASE_URL + 'api/chief/stream')
    let opened = false
    let retry = 0
    events.onerror = () => {
      // A 502 closes EventSource permanently in some browsers.
      if (events.readyState === EventSource.CLOSED && !retry) {
        retry = window.setTimeout(() => setConnection(n => n + 1), 6000)
      }
    }
    events.onopen = () => {
      if (opened) {
        void useAppStore.getState().hydrateBootstrap()
        void useTasksStore.getState().hydrate()
        void useMemoryStore.getState().hydrate()
      }
      opened = true
    }
    events.onmessage = ({data}) => {
      const evt = JSON.parse(data)
      if (evt.type === 'dashboard.profile') {
        const app = useAppStore.getState()
        if (app.hiredPersona?.id === evt.data?.staff_id) app.acceptProfile(evt.data)
        else void app.hydrateBootstrap()
      }
      if (evt.type === 'dashboard.reset') void useAppStore.getState().hydrateBootstrap()
      if (/^(task|approval|job)\./.test(evt.type)) useTasksStore.getState().hydrate()
      if (evt.type === 'memory.consolidated') useMemoryStore.getState().hydrate()
      if (['task.completed', 'task.failed', 'approval.created', 'task.canceled'].includes(evt.type)) {
        usePrivacyStore.getState().hydrate()
      }
      if (evt.type === 'task.completed' && evt.data?.summary) {
        useSessionStore.getState().appendMessage({role:'assistant', content:evt.data.summary, source:'local'})
        pushToast({message:'任务已完成，结果已加入会话'})
      }
    }
    return () => {
      window.clearTimeout(retry)
      events.close()
    }
  }, [connection, health.ok, hiredPersona?.id, hydrateSession, refreshMetrics, stage, pushToast])

  useEffect(() => {
    if (stage !== 'ready') perceptionManager.disableAll()
    else if (hiredPersona) perceptionManager.updateProfile(hiredPersona.traits)
  }, [stage, hiredPersona])

  // Global keyboard shortcuts: ⌘/Ctrl+K Command Palette & Esc Interrupt (≤120ms)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (stage !== 'ready') return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCommandOpen(!commandOpen)
        return
      }
      if (e.key === 'Escape') {
        if (commandOpen) {
          setCommandOpen(false)
          return
        }
        interruptStream()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [commandOpen, interruptStream, setCommandOpen, stage])

  return (
    <MotionConfig reducedMotion="user">
      {!health.ok && health.model !== '检查模型中' &&
        <div role="status" className="pointer-events-none fixed left-1/2 top-3 z-[100] -translate-x-1/2 rounded-xl border border-border bg-surface px-4 py-2 text-xs text-warn shadow-lg">
          后端未连接，正在自动重试。恢复后请重新开启语音。
        </div>}
      {stage !== 'ready' ? (
        <>
          <OnboardingFlow />
          <ToastStack />
        </>
      ) : (
        <div className="ambient-canvas relative h-screen w-screen overflow-hidden">
          {/* Desktop wallpaper hint when Dashboard is collapsed to PetWidget */}
          <AnimatePresence>
            {!dashboardVisible && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.22 }}
                className="flex h-full w-full flex-col items-center justify-center gap-3 p-6 text-center"
              >
                <div className="text-[14px] text-text-2">
                  控制面板已收起，点击右下角挂件随时展开
                </div>
                <button
                  type="button"
                  onClick={() => setDashboardVisible(true)}
                  className="rounded-lg border border-border-strong bg-surface px-4 py-2 text-[13px] font-medium text-text-1 transition-colors hover:bg-surface-2"
                >
                  展开 Deskstaff 面板
                </button>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Main Dashboard Shell */}
          <AnimatePresence>
            {dashboardVisible && (
              <motion.div
                initial={{ opacity: 0, scale: 0.99 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.985 }}
                transition={{ duration: 0.22, ease: [0.2, 0.8, 0.2, 1] }}
                className="ambient-dashboard flex h-full w-full overflow-hidden"
              >
                <Sidebar />

                <div className="flex min-w-0 flex-1 flex-col">
                  <TopBar />

                  <main className="min-h-0 flex-1 overflow-y-auto px-6 py-6">
                    <AnimatePresence mode="wait">
                      <motion.div
                        key={route}
                        initial={{ opacity: 0, y: 6 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        transition={{ duration: 0.16, ease: [0.2, 0.8, 0.2, 1] }}
                        className={route === 'conversation' ? 'h-full' : ''}
                      >
                        {route === 'home' && <HomePage />}
                        {route === 'conversation' && <ConversationPage />}
                        {route === 'personality' && <PersonalityPage />}
                        {route === 'memory' && <MemoryPage />}
                        {route === 'tasks' && <TasksPage />}
                        {route === 'privacy' && <PrivacyPage />}
                        {route === 'settings' && <SettingsPage />}
                        {route === 'inference' && <InferencePage />}
                      </motion.div>
                    </AnimatePresence>
                  </main>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Floating Desktop Pet Widget — ONLY active after onboarding */}
          <PetWidget />
          <CommandPalette />
          <ToastStack />
        </div>
      )}
    </MotionConfig>
  )
}
