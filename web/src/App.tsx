import { useEffect } from 'react'
import { AnimatePresence, motion, MotionConfig } from 'framer-motion'
import { useAppStore } from './stores/appStore'
import { useSessionStore } from './stores/sessionStore'
import { usePetStore } from './stores/petStore'
import { useMemoryStore } from './stores/memoryStore'
import { useTasksStore } from './stores/tasksStore'
import { usePrivacyStore } from './stores/privacyStore'
import { wsClient } from './lib/ws'
import { OnboardingFlow } from './components/onboarding/OnboardingFlow'
import { Sidebar } from './components/layout/Sidebar'
import { TopBar } from './components/layout/TopBar'
import { ScenarioTimeline } from './components/layout/ScenarioTimeline'
import { CommandPalette } from './components/layout/CommandPalette'
import { PetWidget } from './components/pet/PetWidget'
import { ToastStack } from './components/shared/ToastStack'
import { HomePage } from './pages/HomePage'
import { ConversationPage } from './pages/ConversationPage'
import { PersonalityPage } from './pages/PersonalityPage'
import { MemoryPage } from './pages/MemoryPage'
import { TasksPage } from './pages/TasksPage'
import { PrivacyPage } from './pages/PrivacyPage'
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

  // Check backend onboarding state once on boot so tabs opened from desktop pet skip intro
  useEffect(() => {
    hydrateBootstrap()
  }, [hydrateBootstrap])

  // Connect WS & hydrate stores ONLY after onboarding completes (gracefully keeps seeded data when offline)
  useEffect(() => {
    refreshHealth()
    if (stage !== 'ready') return

    // Fire parallel non-blocking backend syncs
    refreshMetrics()
    useTasksStore.getState().hydrate()
    useMemoryStore.getState().hydrate()
    usePrivacyStore.getState().hydrate()

    if (hiredPersona) {
      hydrateSession(hiredPersona)
      usePetStore.getState().setPosition({
        x: usePetStore.getState().position.x,
        y: usePetStore.getState().position.y,
        edge: useAppStore.getState().prefs.petEdge,
      })
      usePetStore.getState().showBubble({
        text: '已就绪。',
        source: 'local',
      })
    }

    wsClient.connect()
    const unsub = wsClient.onEvent((evt) => {
      const pet = usePetStore.getState()
      const session = useSessionStore.getState()

      switch (evt.type) {
        case 'state':
          if (evt.pet) pet.setState(evt.pet)
          break
        case 'asr.partial':
          if (evt.text) pet.showBubble({ text: evt.text, source: 'local', autoDismiss: false })
          break
        case 'llm.delta':
          if (evt.id && evt.text) session.appendDelta(evt.id, evt.text)
          break
        case 'llm.done':
          if (evt.id) session.finishStream(evt.id, evt.usage)
          break
        case 'task.update':
          if (evt.task_id && evt.step) {
            useTasksStore.getState().updateTaskStep(evt.task_id, evt.step)
            pet.setState('working', evt.step)
          }
          break
        case 'memory.write':
          if (evt.layer && evt.content) {
            useMemoryStore.getState().addMemory(evt.layer, evt.content, '后端事件流 · 自动写入')
          }
          break
        case 'privacy.request':
          if (evt.task) {
            usePrivacyStore.getState().appendAudit({
              task: evt.task,
              chars: evt.chars ?? 0,
              target: evt.target ?? '云端 A',
              entitiesCount: evt.entities
                ? Object.values(evt.entities).reduce((a, b) => a + b, 0)
                : 0,
              status: 'masked',
              originalText: '（等待后端 /api/privacy/audit/{id}/diff 返回完整原文）',
              maskedText: '（已脱敏，点击详情查看字段级对照）',
              mappings: [],
            })
            pet.setState('alert')
            pet.showBubble({
              text: `${evt.task} 需脱敏出网 ${evt.chars ?? 0} 字`,
              source: 'cloud',
              isAlert: true,
              actions: [
                {
                  label: '查看详情',
                  primary: true,
                  onClick: () => {
                    setRoute('privacy')
                    pet.setState('idle')
                  },
                },
                { label: '知道了', onClick: () => pet.setState('idle') },
              ],
            })
          }
          break
        case 'proactive.suggest':
          if (evt.text) {
            pet.showBubble({ text: evt.text, source: 'memory', expandable: true })
          }
          break
      }
    })

    const unsubStatus = wsClient.onStatus((connected) => {
      if (!connected && useAppStore.getState().health.mode === 'live') {
        usePetStore.getState().setState('sleep')
        pushToast({ message: 'WebSocket 断开，正在重连…', variant: 'warn' })
      }
    })

    return () => {
      unsub()
      unsubStatus()
      wsClient.disconnect()
    }
  }, [hiredPersona, hydrateSession, pushToast, refreshHealth, refreshMetrics, setRoute, stage])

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
                  <ScenarioTimeline />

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
