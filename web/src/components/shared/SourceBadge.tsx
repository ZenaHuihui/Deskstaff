import { Brain, Camera, Calendar, Cloud, Cpu, Monitor } from 'lucide-react'
import type { SourceKind } from '../../types'
import { cn } from '../../lib/utils'

const META: Record<SourceKind, { label: string; icon: typeof Brain; tone: string }> = {
  memory: { label: '记忆', icon: Brain, tone: 'text-accent bg-accent-soft border-accent/25' },
  camera: { label: '摄像头', icon: Camera, tone: 'text-accent bg-accent-soft border-accent/25' },
  both: { label: '屏幕和摄像头', icon: Camera, tone: 'text-accent bg-accent-soft border-accent/25' },
  screen: { label: '屏幕', icon: Monitor, tone: 'text-[#a5b4fc] bg-primary-soft border-primary/30' },
  calendar: { label: '日程', icon: Calendar, tone: 'text-text-2 bg-white/[0.05] border-border' },
  cloud: { label: '云端', icon: Cloud, tone: 'text-warn bg-warn-soft border-warn/35' },
  local: { label: '本地', icon: Cpu, tone: 'text-accent bg-accent-soft border-accent/25' },
}

interface SourceBadgeProps {
  source: SourceKind
  latencyMs?: number
  onClick?: () => void
  className?: string
  title?: string
}

export function SourceBadge({ source, latencyMs, onClick, className, title }: SourceBadgeProps) {
  const meta = META[source]
  const Icon = meta.icon
  const Comp = onClick ? 'button' : 'span'
  return (
    <Comp
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      title={title}
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-none transition-colors tabular-nums',
        meta.tone,
        onClick && 'cursor-pointer hover:brightness-110',
        className,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" strokeWidth={1.75} />
      <span>{meta.label}</span>
      {latencyMs !== undefined && <span className="opacity-75">· {latencyMs}ms</span>}
    </Comp>
  )
}
