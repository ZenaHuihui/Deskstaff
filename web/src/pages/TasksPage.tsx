import { api } from '../lib/api'
import { useState, useEffect } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { AlertCircle, Plus, X } from 'lucide-react'
import type { TaskItem, TaskStatus } from '../types'
import { isLegalTransition, useTasksStore } from '../stores/tasksStore'
import { useAppStore } from '../stores/appStore'
import { cn } from '../lib/utils'

const COLS: Array<{ status: TaskStatus; title: string; dot: string; hint: string }> = [
  { status: 'draft', title: 'Draft', dot: 'bg-text-3', hint: '待启动' },
  { status: 'active', title: 'Active', dot: 'bg-primary', hint: '推进中' },
  { status: 'blocked', title: 'Blocked', dot: 'bg-warn', hint: '等待你/外部' },
  { status: 'done', title: 'Done', dot: 'bg-accent', hint: '已归档' },
]

const taskLabels: Record<string,string> = {
  FAILED:'失败', GATE_DENIED:'已拒绝', CANCELED:'已取消', EXPIRED:'已过期', RUNNING:'执行中',
  AWAITING_APPROVAL:'待审核', WAITING_EXTERNAL:'等待外部结果', WAITING_USER:'待补充',
  COMPLETED:'已完成', PLANNING:'规划中', PENDING:'待执行', VERIFYING:'核验中',
}

function ManagedTask({task}: {task:TaskItem}) {
  const [open, setOpen] = useState(false)
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof api.managedTask>>>(null)
  const [pending, setPending] = useState(false)
  const [answer, setAnswer] = useState('')
  const toast = useAppStore(s=>s.pushToast)
  useEffect(()=>{
    if (!open) return
    let current = true
    api.managedTask(task.id).then(data=>{
      if (current) {
        setDetail(data)
        if (!data) toast({message:'任务详情读取失败', variant:'warn'})
      }
    })
    return ()=>{current=false}
  }, [open,task.id,task.state,task.updatedAt,toast])
  const act = async (action: Record<string,string>) => {
    setPending(true)
    const result = await api.managedTask(task.id, action)
    setPending(false)
    if (!result) toast({message:'操作未生效，请核对任务状态和外派策略',variant:'warn'})
    else {setDetail(result); setAnswer('')}
    void useTasksStore.getState().hydrate()
  }
  return <>
    <button type="button" className="mt-2 text-xs font-medium text-primary" aria-expanded={open}
      onClick={()=>setOpen(!open)}>{open?'收起':task.state==='AWAITING_APPROVAL'?'审核外派':task.state==='COMPLETED'?'查看完整结果':'任务详情'}</button>
    {open && detail && <div className="mt-2 space-y-2 break-words border-t border-border pt-2 text-xs leading-5">
      {detail.steps.map((s,i)=><p key={i}>{s.title} · {taskLabels[s.state] || s.state}
        {s.inference && ' · 向量注入 ' + s.inference.injection_steps + ' 次'}</p>)}
      {detail.result && <p className="max-h-80 overflow-auto whitespace-pre-wrap select-text">{detail.result}</p>}
      {detail.approval && detail.state==='AWAITING_APPROVAL' && <>
        <p>接收方为 {detail.approval.agent}，将发送以下公开查询及格式要求。</p>
        <p className="rounded bg-bg p-2">{detail.approval.payload.query}</p>
        <p>批准会为该代理创建 30 天授权。「每次询问」仍需逐次审批。</p>
        <div className="flex gap-4">
          <button disabled={pending} className="text-primary" onClick={()=>act({action:'approve', approval_id:detail.approval!.id})}>批准外派</button>
          <button disabled={pending} className="text-warn" onClick={()=>act({action:'reject', approval_id:detail.approval!.id})}>拒绝外派</button>
        </div>
      </>}
      {detail.job && <>
        <p>{detail.job.question}</p>
        <input value={answer} onChange={e=>setAnswer(e.target.value)} placeholder="给外部代理的补充信息" className="w-full rounded border border-border bg-bg p-2"/>
        <button disabled={pending || !answer.trim()} className="text-primary" onClick={()=>act({action:'respond', job_id:detail.job!.id, answer})}>发送补充信息</button>
      </>}
      {task.status==='active' && <button disabled={pending} className="text-warn" onClick={()=>act({action:'cancel'})}>取消任务</button>}
    </div>}
  </>
}

export function TasksPage() {
  const items = useTasksStore((s) => s.items)
  const addTask = useTasksStore((s) => s.addTask)
  const removeTask = useTasksStore(s => s.removeTask)
  const moveTask = useTasksStore((s) => s.moveTask)
  const pushToast = useAppStore((s) => s.pushToast)

  const [dragId, setDragId] = useState<string | null>(null)
  const [overCol, setOverCol] = useState<TaskStatus | null>(null)
  const [newTitle, setNewTitle] = useState('')
  const [pendingBlock, setPendingBlock] = useState<{ task: TaskItem; reason: string } | null>(null)

  const handleDrop = (targetStatus: TaskStatus) => {
    setOverCol(null)
    if (!dragId) return
    const task = items.find((t) => t.id === dragId)
    setDragId(null)
    if (!task || task.status === targetStatus) return

    const check = isLegalTransition(task.status, targetStatus)
    if (!check.ok) {
      pushToast({ message: check.reason || '非法状态转移', variant: 'warn', durationMs: 3600 })
      return
    }

    if (targetStatus === 'blocked') {
      setPendingBlock({ task, reason: task.blockedReason || '' })
      return
    }

    const res = moveTask(task.id, targetStatus)
    if (res.ok) {
      pushToast({ message: `已移至 ${targetStatus}`, variant: 'success' })
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-[1160px] flex-col gap-5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[20px] font-semibold tracking-tight text-text-1">任务看板</h2>
        </div>

        <div className="flex items-center gap-2">
          <input
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing && newTitle.trim()) {
                addTask(newTitle, 'draft')
                setNewTitle('')
              }
            }}
            placeholder="新建任务…"
            className="h-9 w-[210px] rounded-[10px] border border-border bg-surface px-3 text-[13px] text-text-1 placeholder:text-text-3 focus:border-primary/60 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => {
              if (!newTitle.trim()) return
              addTask(newTitle, 'draft')
              setNewTitle('')
            }}
            className="inline-flex h-9 items-center gap-1 rounded-[10px] bg-primary px-3 text-[12.5px] font-medium text-white hover:bg-[#7b6cf0]"
          >
            <Plus className="h-4 w-4" strokeWidth={1.85} />
            添加
          </button>
        </div>
      </div>

      {/* 4-column Kanban */}
      <div className="grid gap-3.5 md:grid-cols-2 xl:grid-cols-4">
        {COLS.map((col) => {
          const colItems = items.filter((t) => t.status === col.status)
          const isOver = overCol === col.status
          return (
            <div
              key={col.status}
              onDragOver={(e) => {
                e.preventDefault()
                if (overCol !== col.status) setOverCol(col.status)
              }}
              onDragLeave={() => setOverCol(null)}
              onDrop={(e) => {
                e.preventDefault()
                handleDrop(col.status)
              }}
              className={cn(
                'flex min-h-[420px] flex-col gap-2.5 rounded-[12px] border p-3 transition-colors',
                isOver
                  ? 'border-primary/60 bg-primary-soft/40'
                  : 'border-border bg-surface/55',
              )}
            >
              <div className="flex items-center justify-between px-1 pb-1">
                <div className="flex items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${col.dot}`} />
                  <span className="text-[13px] font-semibold text-text-1">{col.title}</span>
                  <span className="text-[11.5px] text-text-3 tabular-nums">{colItems.length}</span>
                </div>
                <span className="text-[10.5px] text-text-3">{col.hint}</span>
              </div>

              {colItems.length === 0 ? (
                <div className="flex flex-1 items-center justify-center rounded-lg border border-dashed border-border text-[12px] text-text-3">
                  拖入卡片
                </div>
              ) : (
                colItems.map((task) => (
                  <div
                    key={task.id}
                    draggable={!task.managed}
                    onDragStart={() => setDragId(task.id)}
                    onDragEnd={() => {
                      setDragId(null)
                      setOverCol(null)
                    }}
                    className={cn(
                      'card card-hover p-3.5', !task.managed && 'cursor-grab active:cursor-grabbing',
                      dragId === task.id && 'opacity-50',
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span
                        className={cn(
                          'text-[13.5px] font-medium leading-snug text-text-1',
                          task.status === 'done' && 'line-through text-text-3',
                        )}
                      >
                        {task.title}
                      </span>
                      {task.priority === 'high' && task.status !== 'done' && (
                        <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-warn" />
                      )}
                    </div>

                    <p className="mt-1.5 text-[12px] leading-relaxed whitespace-pre-wrap break-words text-text-2">{task.step}</p>

                    {task.managed && <ManagedTask task={task} />}
                    {task.blockedReason && (
                      <div className="mt-2.5 flex items-start gap-1.5 rounded-lg border border-warn/30 bg-warn-soft px-2.5 py-1.5 text-[11.5px] text-warn">
                        <AlertCircle className="mt-0.5 h-3 w-3 shrink-0" strokeWidth={1.75} />
                        <span>{task.blockedReason}</span>
                      </div>
                    )}

                    <div className="mt-3 flex items-center justify-between text-[11px] text-text-3 tabular-nums">
                      <span>{task.managed ? (task.planner === 'fallback' ? '规则规划' : '模型任务') : '手动任务'}</span>
                      <span>{task.updatedAt.replace('T',' ').slice(5,16)}</span>
                      {task.managed ? (
                        import.meta.env.VITE_PUBLIC_N1X === '1' ? <span>{taskLabels[task.state || ''] || '后台任务'}</span> :
                        <a href={import.meta.env.VITE_CHIEF_URL} target="_blank" rel="noreferrer" className="text-primary">
                          控制台
                        </a>
                      ) : (
                        <button type="button" className="hover:text-warn" onClick={() => {
                          if (window.confirm('确定删除此任务？')) removeTask(task.id)
                        }}>删除</button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          )
        })}
      </div>

      {/* Required "等什么" modal for blocked status */}
      <AnimatePresence>
        {pendingBlock && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-[90] flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm"
            onClick={() => setPendingBlock(null)}
          >
            <motion.div
              initial={{ opacity: 0, y: 10, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 8, scale: 0.98 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-[420px] rounded-[12px] border border-border-strong bg-surface p-5 shadow-overlay"
            >
              <div className="flex items-center justify-between">
                <h3 className="text-[15px] font-semibold text-text-1">填写阻塞原因</h3>
                <button
                  type="button"
                  onClick={() => setPendingBlock(null)}
                  className="text-text-3 hover:text-text-1"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <p className="mt-1.5 text-[12.5px] text-text-2">
                「{pendingBlock.task.title}」移入 blocked 前必须写明正在等什么。
              </p>
              <textarea
                rows={3}
                autoFocus
                value={pendingBlock.reason}
                onChange={(e) => setPendingBlock({ ...pendingBlock, reason: e.target.value })}
                placeholder="例如：等待供应商确认最终含税报价…"
                className="mt-3 w-full resize-none rounded-lg border border-border bg-bg p-2.5 text-[13px] text-text-1 placeholder:text-text-3 focus:border-warn/60 focus:outline-none"
              />
              <div className="mt-4 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setPendingBlock(null)}
                  className="rounded-lg border border-border px-3 py-1.5 text-[12.5px] text-text-2"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const res = moveTask(pendingBlock.task.id, 'blocked', pendingBlock.reason)
                    if (!res.ok) {
                      pushToast({ message: res.reason || '请填写阻塞原因', variant: 'warn' })
                      return
                    }
                    setPendingBlock(null)
                    pushToast({ message: '已移入 blocked 并记录原因', variant: 'info' })
                  }}
                  className="rounded-lg bg-warn px-3.5 py-1.5 text-[12.5px] font-medium text-white"
                >
                  确认保存
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
