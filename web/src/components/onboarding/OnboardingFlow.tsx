import { Volume2, VolumeX } from 'lucide-react'
import { AnimatePresence, motion } from 'framer-motion'
import { useAppStore } from '../../stores/appStore'
import { soundFX } from '../../lib/sound'
import { IntroStage } from './IntroStage'
import { JobPostStage } from './JobPostStage'
import { ResumeDeckStage } from './ResumeDeckStage'
import { FirstRunGuide } from './FirstRunGuide'

export function OnboardingFlow() {
  const stage = useAppStore((s) => s.stage)
  const setStage = useAppStore((s) => s.setStage)
  const soundEnabled = useAppStore((s) => s.soundEnabled)
  const setSoundEnabled = useAppStore((s) => s.setSoundEnabled)
  const hirePersona = useAppStore((s) => s.hirePersona)
  const completeFirstRun = useAppStore((s) => s.completeFirstRun)

  return (
    <div className="ambient-canvas flex min-h-screen flex-col">
      {/* Minimal obsidian top bar */}
      <header className="flex h-[56px] shrink-0 items-center justify-between border-b border-border bg-bg/75 px-6 backdrop-blur-md">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-white/10 bg-gradient-to-br from-primary to-accent/80">
            <span className="h-2.5 w-2.5 rotate-45 rounded-[2px] border-[1.75px] border-white" />
          </div>
          <span className="text-[14px] font-semibold tracking-tight text-text-1">Deskstaff</span>
          <span className="hidden rounded-full border border-border bg-surface px-2 py-0.5 text-[10.5px] text-text-3 sm:inline">
            MiniCPM-o 4.5 · N1X
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              const next = soundFX.toggle()
              setSoundEnabled(next)
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
            title={soundEnabled ? '静音' : '开启音效'}
          >
            {soundEnabled ? (
              <Volume2 className="h-3.5 w-3.5" strokeWidth={1.75} />
            ) : (
              <VolumeX className="h-3.5 w-3.5 text-text-3" strokeWidth={1.75} />
            )}
            <span className="hidden sm:inline">{soundEnabled ? '音效' : '静音'}</span>
          </button>

          {stage !== 'intro' && (
            <button
              type="button"
              onClick={() => setStage('intro')}
              className="h-8 rounded-lg border border-border bg-surface px-2.5 text-[12px] text-text-2 transition-colors hover:border-border-strong hover:text-text-1"
            >
              重播开场
            </button>
          )}
        </div>
      </header>

      <AnimatePresence mode="wait">
        <motion.main
          key={stage}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.14, ease: [0.2, 0.8, 0.2, 1] }}
          className="flex flex-1 flex-col"
        >
          {stage === 'intro' && <IntroStage onNext={() => setStage('job')} />}
          {stage === 'job' && (
            <JobPostStage
              onBack={() => setStage('intro')}
              onBroadcastDone={() => setStage('deck')}
            />
          )}
          {stage === 'deck' && <ResumeDeckStage onHired={hirePersona} />}
          {stage === 'guide' && <FirstRunGuide onComplete={completeFirstRun} />}
        </motion.main>
      </AnimatePresence>
    </div>
  )
}
