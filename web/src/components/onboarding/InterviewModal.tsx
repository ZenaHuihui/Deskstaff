import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowRight, Check, Send, Trash2 } from 'lucide-react'
import type { Persona } from '../../types'
import { api } from '../../lib/api'
import { Portrait } from '../shared/Portrait'
import { ConfirmModal } from '../shared/ConfirmModal'

interface InterviewModalProps {
  persona: Persona | null
  onCloseToDeck: () => void
  onReject: (persona: Persona) => void
  onHire: (persona: Persona) => void
}

const PRESETS: Array<{ key: keyof Persona['interviewAnswers']; label: string; text: string }> = [
  { key: 'procrastinate', label: '怎么治我拖延', text: '我早上经常起不来还爱拖延，你打算怎么治我？' },
  { key: 'multitask', label: '忙不过来怎么分工', text: '如果我忙着做任务 A 腾不出空做子任务 B，你怎么配合？' },
  { key: 'weakness', label: '最大的短板', text: '坦白说，你性格最大的缺点是什么？' },
  { key: 'seriousCheck', label: '测试：别嬉皮笑脸的', text: '别嬉皮笑脸的，现在严肃回答我！' },
]

export function InterviewModal({ persona, onCloseToDeck, onReject, onHire }: InterviewModalProps) {
  const [messages, setMessages] = useState<Array<{ role: 'user' | 'bot'; text: string }>>([])
  const [input, setInput] = useState('')
  const [asking, setAsking] = useState(false)
  const [rejectConfirmOpen, setRejectConfirmOpen] = useState(false)
  const chatEndRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (persona) {
      setMessages([
        {
          role: 'bot',
          text: `你好，我是 ${persona.name}（${persona.mbti} · ${persona.personalityType}）。${persona.catchphrase.replace(/[“”]/g, '')} 可以布置一个真实任务试试我。`,
        },
      ])
      setInput('')
    }
  }, [persona])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, asking])

  const ask = async (text: string, presetKey?: keyof Persona['interviewAnswers']) => {
    const q = text.trim()
    if (!q || !persona || asking) return
    setInput('')
    setMessages((prev) => [...prev, { role: 'user', text: q }])
    setAsking(true)
    try {
      const reply = await api.sendInterviewMessage(persona, q, presetKey)
      setMessages((prev) => [...prev, { role: 'bot', text: reply }])
    } catch (err) {
      setInput(q)
      setMessages(prev => [...prev, { role: 'bot', text: '调用失败 · ' + (err instanceof Error ? err.message : '无法连接模型') }])
    } finally { setAsking(false) }
  }

  return (
    <>
      <AnimatePresence>
        {persona && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            className="fixed inset-0 z-[80] flex items-center justify-center bg-black/72 p-4 backdrop-blur-md"
          >
            <motion.div
              initial={{ opacity: 0, y: 14, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 10, scale: 0.98 }}
              transition={{ duration: 0.22, ease: [0.2, 0.8, 0.2, 1] }}
              className="grid h-[min(640px,86vh)] w-full max-w-[920px] grid-cols-1 overflow-hidden rounded-[12px] border border-border-strong bg-surface shadow-float md:grid-cols-[300px_1fr]"
            >
              {/* Left: Persona Dossier */}
              <aside className="flex flex-col gap-4 overflow-y-auto border-b border-border bg-bg/85 p-5 md:border-b-0 md:border-r">
                <div className="flex items-center gap-3">
                  <Portrait
                    id={persona.id}
                    bg={persona.avatarBg}
                    className="h-[68px] w-[58px] border border-border-strong"
                  />
                  <div className="min-w-0">
                    <div className="text-[18px] font-semibold text-text-1">{persona.name}</div>
                    <div className="text-[12px] text-text-3">{persona.englishName}</div>
                    <div className="mt-1 inline-flex items-center gap-1.5 rounded-full border border-border-strong bg-surface-2 px-2 py-0.5 text-[10.5px] font-medium text-text-2">
                      <span>{persona.mbti}</span>
                      <span className="text-text-3">·</span>
                      <span>{persona.personalityType}</span>
                    </div>
                  </div>
                </div>

                <blockquote className="rounded-lg border-l-2 border-primary bg-surface p-3 text-[12.5px] leading-relaxed text-text-2">
                  {persona.catchphrase}
                </blockquote>

                {/* Trait bars */}
                <div className="space-y-2">
                  <div className="text-[11px] font-medium tracking-[0.08em] text-text-3">
                    人格特征向量（大五）
                  </div>
                  {[
                    { label: '开放性', val: persona.traits.openness },
                    { label: '尽责性', val: persona.traits.conscientiousness },
                    { label: '外向性', val: persona.traits.extraversion },
                    { label: '宜人性', val: persona.traits.agreeableness },
                    { label: '情绪稳定性', val: persona.traits.emotionalStability },
                  ].map((item) => (
                    <div key={item.label} className="space-y-1">
                      <div className="flex justify-between text-[11.5px]">
                        <span className="text-text-2">{item.label}</span>
                        <span className="text-text-3 tabular-nums">{item.val}</span>
                      </div>
                      <div className="h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
                        <div
                          className="h-full rounded-full bg-primary transition-all duration-300"
                          style={{ width: `${item.val}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {persona.specialties.map((s) => (
                    <span
                      key={s}
                      className="rounded-full border border-border bg-surface-2 px-2 py-0.5 text-[11px] text-text-2"
                    >
                      {s}
                    </span>
                  ))}
                </div>
              </aside>

              {/* Right: Interview Chat */}
              <section className="flex min-h-0 flex-col bg-surface">
                <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
                  <div>
                    <div className="text-[14px] font-semibold text-text-1">
                      实时面试 · {persona.name}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={onCloseToDeck}
                    className="rounded-lg border border-border px-2.5 py-1 text-[12px] text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
                  >
                    放回牌堆
                  </button>
                </div>

                <div className="flex-1 space-y-3 overflow-y-auto bg-bg/50 px-5 py-4">
                  {messages.map((m, idx) => (
                    <div
                      key={idx}
                      className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
                    >
                      <div
                        className={`max-w-[82%] rounded-[16px] px-3.5 py-2.5 text-[13.5px] leading-relaxed ${
                          m.role === 'user'
                            ? 'rounded-br-[4px] bg-primary text-white'
                            : 'rounded-bl-[4px] border border-border bg-surface-2 text-text-1'
                        }`}
                      >
                        {m.text}
                      </div>
                    </div>
                  ))}
                  {asking && (
                    <div className="flex justify-start">
                      <div className="inline-flex items-center gap-1.5 rounded-[16px] rounded-bl-[4px] border border-border bg-surface-2 px-3.5 py-2.5 text-text-3">
                        <span className="dot-pulse-1 h-1.5 w-1.5 rounded-full bg-primary" />
                        <span className="dot-pulse-2 h-1.5 w-1.5 rounded-full bg-primary" />
                        <span className="dot-pulse-3 h-1.5 w-1.5 rounded-full bg-primary" />
                      </div>
                    </div>
                  )}
                  <div ref={chatEndRef} />
                </div>

                {/* Preset questions */}
                <div className="flex flex-wrap gap-1.5 border-t border-border bg-surface px-4 py-2.5">
                  {PRESETS.map((p) => (
                    <button
                      key={p.key}
                      type="button"
                      onClick={() => ask(p.text, p.key)}
                      className="rounded-full border border-border bg-bg/70 px-2.5 py-1 text-[11.5px] text-text-2 transition-colors hover:border-primary/45 hover:text-text-1"
                    >
                      {p.label}
                    </button>
                  ))}
                </div>

                {/* Input */}
                <div className="flex items-center gap-2 border-t border-border px-4 py-3">
                  <input
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault()
                        ask(input)
                      }
                    }}
                    placeholder="可以布置一个真实任务，看它怎么做…"
                    className="flex-1 rounded-[12px] border border-border bg-bg px-3.5 py-2 text-[13.5px] text-text-1 placeholder:text-text-3 focus:border-primary/70 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => ask(input)}
                    className="inline-flex h-9 w-9 items-center justify-center rounded-[10px] bg-primary text-white transition-colors hover:bg-[#7b6cf0]"
                  >
                    <Send className="h-4 w-4" strokeWidth={1.75} />
                  </button>
                </div>

                {/* Footer actions */}
                <div className="flex items-center justify-between border-t border-border bg-bg/75 px-4 py-3">
                  <button
                    type="button"
                    onClick={() => setRejectConfirmOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-warn/30 bg-warn-soft px-3 py-1.5 text-[12.5px] font-medium text-warn transition-colors hover:bg-warn/20"
                  >
                    <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                    淘汰
                  </button>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={onCloseToDeck}
                      className="rounded-lg border border-border px-3 py-1.5 text-[12.5px] text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
                    >
                      再看看其他人
                    </button>
                    <button
                      type="button"
                      onClick={() => onHire(persona)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-4 py-1.5 text-[12.5px] font-semibold text-[#061314] transition-opacity hover:opacity-90"
                    >
                      <Check className="h-3.5 w-3.5" strokeWidth={2.5} />
                      录用并开始工作
                      <ArrowRight className="h-3.5 w-3.5" strokeWidth={2} />
                    </button>
                  </div>
                </div>
              </section>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      <ConfirmModal
        open={rejectConfirmOpen}
        title={`淘汰「${persona?.name || ''}」？`}
        description="淘汰后将移入左侧回收站。"
        confirmText="确认淘汰"
        onConfirm={() => {
          setRejectConfirmOpen(false)
          if (persona) onReject(persona)
        }}
        onCancel={() => setRejectConfirmOpen(false)}
      />
    </>
  )
}
