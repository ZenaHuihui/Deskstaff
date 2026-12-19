import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { ArrowRight } from 'lucide-react'
import { soundFX } from '../../lib/sound'

interface IntroStageProps {
  onNext: () => void
}

const SEGMENTS = [
  { text: '你想不想拥有一个', speed: 82 },
  { text: '……', speed: 220 },
  { text: '\n属于你自己的私人秘书？', speed: 78 },
]

export function IntroStage({ onNext }: IntroStageProps) {
  const [typed, setTyped] = useState('')
  const [done, setDone] = useState(false)

  useEffect(() => {
    let cancelled = false
    async function run() {
      setTyped('')
      setDone(false)
      let acc = ''
      for (const seg of SEGMENTS) {
        for (const ch of seg.text) {
          if (cancelled) return
          acc += ch
          setTyped(acc)
          await new Promise((r) => setTimeout(r, seg.speed))
        }
        await new Promise((r) => setTimeout(r, 160))
      }
      if (!cancelled) setDone(true)
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="flex flex-1 items-center justify-center px-6 py-12">
      <div className="flex max-w-[760px] flex-col items-center text-center">
        <motion.div
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4 }}
          className="mb-7 inline-flex items-center gap-2 rounded-full border border-border bg-surface/80 px-3.5 py-1 text-[11px] font-medium tracking-[0.14em] text-text-2"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-accent" />
          <span>HIRE A STAFFER, NOT A CHATBOX</span>
        </motion.div>

        <h1 className="min-h-[2.45em] whitespace-pre-line bg-gradient-to-b from-white to-[#b9c6ff] bg-clip-text text-[clamp(32px,5vw,56px)] font-bold leading-[1.22] tracking-[-0.025em] text-transparent">
          {typed}
          <span className="caret-blink ml-0.5 inline-block h-[0.9em] w-[2px] align-middle bg-accent" />
        </h1>

        <motion.p
          initial={false}
          animate={{ opacity: done ? 1 : 0, y: done ? 0 : 10 }}
          transition={{ duration: 0.5, ease: [0.2, 0.8, 0.2, 1] }}
          className="mt-6 flex flex-wrap items-center justify-center gap-x-3 gap-y-2 text-[14.5px] text-text-2"
        >
          <span>性格可养成</span>
          <span className="h-1 w-1 rounded-full bg-border-strong" />
          <span>日常事务</span>
          <span className="h-1 w-1 rounded-full bg-border-strong" />
          <span>私人记忆</span>
          <span className="h-1 w-1 rounded-full bg-border-strong" />
          <span>工作跟进</span>
          <span className="h-1 w-1 rounded-full bg-border-strong" />
          <span>意图识别主动沟通</span>
        </motion.p>

        <motion.div
          initial={false}
          animate={{ opacity: done ? 1 : 0, y: done ? 0 : 14 }}
          transition={{ duration: 0.5, delay: 0.12, ease: [0.2, 0.8, 0.2, 1] }}
          className="mt-10 flex flex-col items-center gap-3.5"
        >
          <button
            type="button"
            onClick={() => {
              soundFX.playAccept()
              onNext()
            }}
            className="group inline-flex items-center gap-2.5 rounded-[12px] bg-primary px-7 py-3.5 text-[14.5px] font-medium text-white transition-all duration-150 hover:bg-[#7b6cf0]"
          >
            <span>发布招聘岗位</span>
            <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" strokeWidth={1.85} />
          </button>
        </motion.div>
      </div>
    </div>
  )
}
