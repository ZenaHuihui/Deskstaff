import { useMemo } from 'react'
import { getPortraitSvg } from '../../data/avatars'
import { cn } from '../../lib/utils'

interface PortraitProps {
  id: string
  className?: string
  bg?: string
}

export function Portrait({ id, className, bg }: PortraitProps) {
  const html = useMemo(() => getPortraitSvg(id), [id])
  return (
    <div
      className={cn('overflow-hidden shrink-0 select-none', className)}
      style={bg ? { background: bg } : undefined}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}
