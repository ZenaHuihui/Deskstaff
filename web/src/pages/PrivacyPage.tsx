import { useState } from 'react'
import { Check, Lock, ShieldCheck, Trash2 } from 'lucide-react'
import type { NetworkPolicy } from '../types'
import { usePrivacyStore } from '../stores/privacyStore'
import { useAppStore } from '../stores/appStore'
import { ConfirmModal } from '../components/shared/ConfirmModal'
import { cn, formatNumber } from '../lib/utils'

function highlightMaskedText(text: string) {
  const parts = text.split(/(⟨[A-Z]+_\d+⟩)/g)
  return parts.map((part, i) => {
    if (/^⟨[A-Z]+_\d+⟩$/.test(part)) {
      return (
        <mark
          key={i}
          className="rounded border border-accent/35 bg-accent-soft px-1 py-0.5 font-mono text-[12px] text-accent"
        >
          {part}
        </mark>
      )
    }
    return <span key={i}>{part}</span>
  })
}

const POLICIES: Array<{ value: NetworkPolicy; label: string; desc: string }> = [
  { value: 'allow', label: '允许联网', desc: '命中白名单的复杂任务自动脱敏出网' },
  { value: 'ask', label: '每次询问', desc: '每次出网前弹窗确认并展示脱敏预览' },
  { value: 'deny', label: '永久禁止', desc: '强制 100% 离线，所有任务仅走本地 12B' },
]

export function PrivacyPage() {
  const audits = usePrivacyStore((s) => s.audits)
  const selectedId = usePrivacyStore((s) => s.selectedAuditId)
  const selectAudit = usePrivacyStore((s) => s.selectAudit)
  const loadAuditDiff = usePrivacyStore((s) => s.loadAuditDiff)
  const policy = usePrivacyStore((s) => s.policy)
  const setPolicy = usePrivacyStore((s) => s.setPolicy)
  const localMappingTotal = usePrivacyStore((s) => s.localMappingTotal)
  const clearMapping = usePrivacyStore((s) => s.clearMapping)
  const pushToast = useAppStore((s) => s.pushToast)

  const [confirmClear, setConfirmClear] = useState(false)

  const selected = audits.find((a) => a.id === selectedId) || audits[0] || null

  return (
    <div className="mx-auto flex w-full max-w-[920px] flex-col gap-5 py-2">
      {/* Header summary */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 className="text-[20px] font-semibold tracking-tight text-text-1">
            隐私与脱敏审计
          </h2>
        </div>

        <div className="flex items-center gap-2 rounded-full border border-accent/30 bg-accent-soft px-3 py-1 text-[12px] text-accent tabular-nums">
          <Lock className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span>本地映射表：{localMappingTotal} 条</span>
        </div>
      </div>

      {/* Outbound audit table */}
      <section className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <div className="flex items-center gap-2 text-[13.5px] font-medium text-text-1">
            <ShieldCheck className="h-4 w-4 text-accent" strokeWidth={1.75} />
            出网审计记录
          </div>
          <span className="text-[11.5px] text-text-3 tabular-nums">共 {audits.length} 条</span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-[13px]">
            <thead className="border-b border-border bg-bg/50 text-[11.5px] font-medium text-text-3">
              <tr>
                <th className="px-5 py-2.5">时间</th>
                <th className="px-4 py-2.5">任务</th>
                <th className="px-4 py-2.5 text-right">字符</th>
                <th className="px-4 py-2.5">目标</th>
                <th className="px-4 py-2.5">状态</th>
                <th className="px-5 py-2.5 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {audits.map((row) => {
                const active = selected?.id === row.id
                return (
                  <tr
                    key={row.id}
                    onClick={() => {
                      selectAudit(row.id)
                      loadAuditDiff(row.id)
                    }}
                    className={cn(
                      'cursor-pointer transition-colors',
                      active ? 'bg-surface-2' : 'hover:bg-white/[0.025]',
                    )}
                  >
                    <td className="px-5 py-3 font-mono text-[12px] text-text-2 tabular-nums">
                      {row.time}
                    </td>
                    <td className="px-4 py-3 font-medium text-text-1">{row.task}</td>
                    <td className="px-4 py-3 text-right font-mono text-[12px] text-text-2 tabular-nums">
                      {formatNumber(row.chars)}
                    </td>
                    <td className="px-4 py-3 text-text-2">{row.target}</td>
                    <td className="px-4 py-3">
                      <span
                        className={cn(
                          'inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium',
                          row.status === 'blocked'
                            ? 'border-accent/30 bg-accent-soft text-accent'
                            : 'border-warn/35 bg-warn-soft text-warn',
                        )}
                      >
                        {row.status === 'blocked' ? '已拦截回落本地' : `已脱敏 ${row.entitiesCount} 项`}
                      </span>
                    </td>
                    <td className="px-5 py-3 text-right">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          selectAudit(row.id)
                        }}
                        className="text-[12px] font-medium text-primary hover:underline"
                      >
                        详情
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Field-level Redaction Diff */}
      {selected && (
        <section className="card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
            <div>
              <div className="text-[13.5px] font-medium text-text-1">
                脱敏对照 · {selected.task}
              </div>
              <div className="text-[11.5px] text-text-3 tabular-nums">
                {selected.time} · 目标 {selected.target} · {formatNumber(selected.chars)} 字符
              </div>
            </div>
            <button
              type="button"
              disabled={selected.mappings.length === 0}
              onClick={() => setConfirmClear(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-[12px] text-text-2 transition-colors hover:border-warn/45 hover:bg-warn-soft hover:text-warn disabled:opacity-40"
            >
              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
              清除本次映射（{selected.mappings.length}）
            </button>
          </div>

          <div className="grid divide-y divide-border md:grid-cols-2 md:divide-x md:divide-y-0">
            <div className="p-5">
              <div className="mb-2 text-[11px] font-medium tracking-[0.08em] text-text-3">
                原文
              </div>
              <p className="rounded-lg border border-border bg-bg p-3.5 text-[13.5px] leading-[1.7] text-text-1">
                {selected.originalText}
              </p>
            </div>

            <div className="p-5">
              <div className="mb-2 text-[11px] font-medium tracking-[0.08em] text-warn">
                出网内容（脱敏网关输出）
              </div>
              <p className="rounded-lg border border-warn/25 bg-bg p-3.5 text-[13.5px] leading-[1.7] text-text-1">
                {highlightMaskedText(selected.maskedText)}
              </p>
            </div>
          </div>

          {selected.mappings.length > 0 && (
            <div className="border-t border-border bg-bg/45 px-5 py-3.5">
              <div className="mb-2 text-[11px] font-medium text-text-3">
                映射字典
              </div>
              <div className="flex flex-wrap gap-2">
                {selected.mappings.map((m) => (
                  <span
                    key={m.placeholder}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 py-1 text-[11.5px]"
                  >
                    <code className="font-mono text-accent">{m.placeholder}</code>
                    <span className="text-text-3">→</span>
                    <span className="text-text-1">{m.original}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Network Policy selector */}
      <section className="card p-5">
        <div className="mb-3 text-[13.5px] font-medium text-text-1">联网策略</div>
        <div className="grid gap-2.5 sm:grid-cols-3">
          {POLICIES.map((p) => {
            const active = policy === p.value
            return (
              <button
                key={p.value}
                type="button"
                onClick={() => {
                  setPolicy(p.value)
                  pushToast({ message: `联网策略已切换为「${p.label}」`, variant: 'info' })
                }}
                className={cn(
                  'flex flex-col items-start rounded-[10px] border p-3.5 text-left transition-colors',
                  active
                    ? 'border-primary/55 bg-primary-soft'
                    : 'border-border bg-bg/50 hover:border-border-strong',
                )}
              >
                <div className="flex w-full items-center justify-between">
                  <span className="text-[13px] font-medium text-text-1">{p.label}</span>
                  <span
                    className={cn(
                      'flex h-4 w-4 items-center justify-center rounded-full border',
                      active ? 'border-primary bg-primary text-white' : 'border-border-strong',
                    )}
                  >
                    {active && <Check className="h-2.5 w-2.5" strokeWidth={3} />}
                  </span>
                </div>
                <p className="mt-1.5 text-[11.5px] leading-snug text-text-2">{p.desc}</p>
              </button>
            )
          })}
        </div>
      </section>

      <ConfirmModal
        open={confirmClear}
        title="清除本次本地映射？"
        description="清除后，该条历史出网记录中的占位符将无法再自动还原为真实名称。"
        affectedLabel={`${selected?.mappings.length || 0} 条实体映射`}
        confirmText="确认清除"
        onConfirm={() => {
          if (selected) {
            clearMapping(selected.id)
            pushToast({ message: '已清除本次本地映射记录', variant: 'success' })
          }
          setConfirmClear(false)
        }}
        onCancel={() => setConfirmClear(false)}
      />
    </div>
  )
}
