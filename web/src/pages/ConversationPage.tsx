import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Brain,
  Camera,
  ChevronDown,
  ChevronRight,
  GitBranch,
  Mic,
  Send,
  Square,
  Wrench,
} from 'lucide-react'
import type { ChatMessage } from '../types'
import { useSessionStore } from '../stores/sessionStore'
import { useAppStore } from '../stores/appStore'
import { usePrivacyStore } from '../stores/privacyStore'
import { usePerceptionStore } from '../stores/perceptionStore'
import { perceptionManager } from '../lib/perception'
import { api } from '../lib/api'
import { SourceBadge } from '../components/shared/SourceBadge'
import { cn } from '../lib/utils'

function ToolMessageCard({ msg }: { msg: ChatMessage }) {
  const [expanded, setExpanded] = useState(false)
  const steps = msg.toolSteps || []
  return (
    <div className="mx-auto w-full max-w-[680px]">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-3 rounded-[10px] border border-border bg-surface px-3.5 py-2 text-left text-[12.5px] text-text-2 transition-colors hover:border-border-strong hover:bg-surface-2"
      >
        <span className="flex items-center gap-2 min-w-0">
          <Wrench className="h-3.5 w-3.5 shrink-0 text-text-3" strokeWidth={1.75} />
          <span className="truncate">{msg.toolSummary || '工具调用'}</span>
        </span>
        <span className="flex shrink-0 items-center gap-2">
          {msg.where && <SourceBadge source={msg.where} />}
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-text-3" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-text-3" />
          )}
        </span>
      </button>

      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.16 }}
            className="overflow-hidden"
          >
            <div className="mt-1.5 space-y-1.5 rounded-[10px] border border-border bg-bg/80 p-3 font-mono text-[11.5px]">
              {steps.map((step) => (
                <div key={step.phase} className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-start gap-2">
                    <span
                      className={cn(
                        'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full',
                        step.status === 'done'
                          ? 'bg-accent'
                          : step.status === 'running'
                            ? 'bg-primary'
                            : 'bg-text-3/40',
                      )}
                    />
                    <span className="w-[62px] shrink-0 text-text-3">{step.label}</span>
                    <span className="text-text-2">{step.detail}</span>
                  </div>
                  <span className="shrink-0 text-text-3 tabular-nums">
                    {step.where === 'cloud' ? 'cloud' : 'local'}
                    {step.ms ? ` · ${step.ms}ms` : ''}
                  </span>
                </div>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

function ActiveVision() {
  const {camera,screen,pausedAll,mic,wsConnected} = usePerceptionStore()
  if (pausedAll || (!camera.active && !screen.active)) return null
  return <div className="mb-2 flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface px-3 py-2 text-xs text-text-2">
    {([['屏幕',screen],['摄像头',camera]] as const).map(([name,channel]) => channel.active &&
      <div className="flex items-center gap-2" key={name}>
        {channel.previewUrl && <img className="h-12 w-16 rounded bg-bg object-contain" alt={name+'预览'} src={channel.previewUrl}/>}
        <div><div className="font-medium text-text-1">{name}</div>
          {channel.framesSent ? '模型已处理 '+channel.framesSent+' 帧' : channel.previewUrl ? '本地预览' : '等待画面'}
        </div>
      </div>)}
    <div className="ml-auto text-[11px]">
      {camera.active && screen.active && <div>上方屏幕 · 下方摄像头</div>}
      {mic.active ? (wsConnected ? '通话按帧发送' : '等待通话连接') : '随消息发送 · 开麦后连续发送'}
    </div>
  </div>
}

export function ConversationPage() {
  const messages = useSessionStore((s) => s.messages)
  const streaming = useSessionStore((s) => s.streaming)
  const sendUserMessage = useSessionStore((s) => s.sendUserMessage)
  const interruptStream = useSessionStore((s) => s.interruptStream)
  const setRoute = useAppStore((s) => s.setRoute)
  const selectAudit = usePrivacyStore((s) => s.selectAudit)
  const pushToast = useAppStore((s) => s.pushToast)
  const profile = useAppStore(s => s.profile)
  const inference = useSessionStore(s => s.lastInference)
  const cameraActive = usePerceptionStore(s => s.camera.active)
  const connected = usePerceptionStore(s => s.wsConnected)
  const micActive = usePerceptionStore((s) => s.mic.active)

  const [input, setInput] = useState('')
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, streaming])

  const send = () => {
    if (!input.trim() || streaming) return
    const text = input
    setInput('')
    sendUserMessage(text)
  }

  return (
    <div className="mx-auto flex h-full w-full max-w-[760px] flex-col">
      {/* Messages stream */}
      <div className="flex-1 space-y-4 overflow-y-auto pb-6 pr-1">
        {messages.map((msg) => {
          if (msg.role === 'system') {
            return (
              <div key={msg.id} className="flex justify-center">
                <span className="rounded-full border border-border bg-surface px-3 py-1 text-[11.5px] text-text-3">
                  {msg.content}
                </span>
              </div>
            )
          }

          if (msg.role === 'memory-ref') {
            return (
              <div key={msg.id} className="flex justify-center">
                <button
                  type="button"
                  onClick={() => setRoute('memory')}
                  className="inline-flex items-center gap-1.5 rounded-full border border-accent/25 bg-accent-soft px-3 py-1 text-[11.5px] text-accent transition-opacity hover:opacity-85"
                >
                  <Brain className="h-3 w-3" strokeWidth={1.75} />
                  <span>{msg.content}</span>
                </button>
              </div>
            )
          }

          if (msg.role === 'tool') {
            return <ToolMessageCard key={msg.id} msg={msg} />
          }

          const isUser = msg.role === 'user'
          return (
            <div
              key={msg.id}
              className={cn('flex flex-col', isUser ? 'items-end' : 'items-start')}
            >
              <div
                className={cn(
                  'max-w-[84%] whitespace-pre-wrap break-words rounded-[16px] px-4 py-2.5 text-[14px] leading-[1.6]',
                  isUser
                    ? 'rounded-br-[4px] bg-primary text-white'
                    : 'rounded-bl-[4px] border border-border bg-surface text-text-1',
                )}
              >
                {msg.content || (!msg.interrupted && (
                  <span className="inline-flex items-center gap-1 py-1 text-text-3">
                    <span className="dot-pulse-1 h-1.5 w-1.5 rounded-full bg-primary" />
                    <span className="dot-pulse-2 h-1.5 w-1.5 rounded-full bg-primary" />
                    <span className="dot-pulse-3 h-1.5 w-1.5 rounded-full bg-primary" />
                  </span>
                ))}
                {msg.interrupted && (
                  <span className="ml-2 inline-block rounded border border-warn/35 bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                    已停止
                  </span>
                )}
              </div>

              {/* Attribution pill & latency */}
              {!isUser && (
                <div className="mt-1.5 flex items-center gap-2 px-1">
                  {msg.source && (
                    <SourceBadge
                      source={msg.source}
                      latencyMs={msg.latencyMs}
                      title={
                        msg.source === 'cloud'
                          ? '点击查看本次脱敏前后对照'
                          : undefined
                      }
                      onClick={
                        msg.source === 'cloud'
                          ? () => {
                              if (msg.auditId) selectAudit(msg.auditId)
                              setRoute('privacy')
                            }
                          : undefined
                      }
                    />
                  )}
                  <span className="text-[11px] text-text-3 tabular-nums">{msg.timestamp}</span>
                </div>
              )}
            </div>
          )
        })}
        <div ref={endRef} />
      </div>

      {profile && (
        <button type="button" onClick={() => setRoute('personality')}
          className="mb-2 self-start text-left text-[11px] text-text-3 hover:text-primary">
          通话记忆{profile.call_memory ? '开启' : '关闭'} · 自动演化{profile.learning ? '开启' : '暂停'}
          {(profile.learning || profile.call_memory) && ' · 语音由后端转写，不保存录音'} · 管理
        </button>
      )}
      <ActiveVision />
      {/* Composer */}
      <div className="card shrink-0 p-2.5 transition-colors focus-within:border-primary/60">
        <div className="flex items-end gap-2">
          <textarea
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return
              if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                e.preventDefault()
                send()
              } else if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                send()
              }
            }}
            placeholder="发消息给 Deskstaff…（⌘/Ctrl+Enter 发送 · Esc 打断输出）"
            className="max-h-[120px] min-h-[38px] flex-1 resize-none bg-transparent px-2 py-2 text-[14px] text-text-1 placeholder:text-text-3 focus:outline-none"
          />

          {streaming ? (
            <button
              type="button"
              onClick={interruptStream}
              className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-warn/40 bg-warn-soft px-3 text-[12.5px] font-medium text-warn transition-colors hover:bg-warn/20"
            >
              <Square className="h-3 w-3 fill-current" />
              停止
            </button>
          ) : (
            <button
              type="button"
              onClick={send}
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-primary text-white transition-colors hover:bg-[#7b6cf0]"
              title="发送"
            >
              <Send className="h-4 w-4" strokeWidth={1.75} />
            </button>
          )}
        </div>

        {/* 3 embedded quick actions per design doc §4.3 */}
        <div className="mt-2 flex items-center justify-between border-t border-border pt-2">
          <div className="flex items-center gap-1">
            {[
              {
                label: '截图提问',
                icon: Camera,
                onClick: async () => {
                  const existing = usePerceptionStore.getState().screen.active
                  try {
                    if (await perceptionManager.screenshot()) {
                      sendUserMessage(input.trim() || '分析当前屏幕内容', {source:'screen'})
                      setInput('')
                    } else pushToast({message:'未获得屏幕画面',variant:'warn'})
                  } finally {
                    if (!existing) perceptionManager.disableScreen()
                  }
                },
              },
              {
                label: cameraActive ? '关闭摄像头' : '摄像头',
                icon: Camera,
                active: cameraActive,
                onClick: async () => {
                  if (cameraActive) perceptionManager.disableCamera()
                  else if (!await perceptionManager.enableCamera())
                    pushToast({message:usePerceptionStore.getState().camera.lastError || '无法打开摄像头',variant:'warn'})
                },
              },
              {
                label: micActive ? (connected ? '结束语音' : '连接中') : '语音',
                icon: Mic,
                active: micActive,
                onClick: async () => {
                  if (streaming) return pushToast({message:'请等当前问题回复完成再开麦'})
                  if (micActive) {
                    perceptionManager.disableMic()
                    pushToast({ message: '已停止麦克风实时传输', variant: 'info' })
                  } else {
                    const ok = await perceptionManager.enableMic()
                    if (ok) pushToast({ message: '麦克风已开启，正在连接模型', variant: 'info' })
                  }
                },
              },
              {
                label: '派发子任务',
                icon: GitBranch,
                onClick: () => {
                  if (!input.trim()) return pushToast({message:'请先输入任务要求'})
                  sendUserMessage(input, {forceTool:true})
                  setInput('')
                },
              },
            ].map((act) => {
              const Icon = act.icon
              return (
                <button
                  key={act.label}
                  type="button"
                  onClick={act.onClick}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[12px] transition-colors',
                    'active' in act && act.active
                      ? 'bg-accent-soft text-accent'
                      : 'text-text-2 hover:bg-surface-2 hover:text-text-1',
                  )}
                >
                  <Icon
                    className={cn('h-3.5 w-3.5', 'active' in act && act.active ? 'text-accent' : 'text-text-3')}
                    strokeWidth={1.75}
                  />
                  <span>{act.label}</span>
                </button>
              )
            })}
          </div>
          <span className="hidden text-[11px] text-text-3 sm:inline">{micActive ? (inference || '通话中 · Esc 挂断') : inference || 'Esc 随时中断'}</span>
        </div>
      </div>
    </div>
  )
}
