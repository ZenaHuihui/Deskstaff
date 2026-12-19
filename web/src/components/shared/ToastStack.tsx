import { AnimatePresence, motion } from 'framer-motion'
import { AlertCircle, CheckCircle2, Info, RotateCcw, X } from 'lucide-react'
import { useAppStore } from '../../stores/appStore'

export function ToastStack() {
  const toasts = useAppStore((s) => s.toasts)
  const dismiss = useAppStore((s) => s.dismissToast)

  return (
    <div className="pointer-events-none fixed bottom-5 left-1/2 z-[110] flex -translate-x-1/2 flex-col items-center gap-2">
      <AnimatePresence mode="popLayout">
        {toasts.map((t) => {
          const Icon =
            t.variant === 'success'
              ? CheckCircle2
              : t.variant === 'warn'
                ? AlertCircle
                : Info
          const iconColor =
            t.variant === 'success'
              ? 'text-accent'
              : t.variant === 'warn'
                ? 'text-warn'
                : 'text-primary'
          return (
            <motion.div
              key={t.id}
              layout
              initial={{ opacity: 0, y: 12, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 8, scale: 0.96 }}
              transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
              className="pointer-events-auto relative flex items-center gap-2.5 overflow-hidden rounded-full border border-border-strong bg-surface-2/95 px-3.5 py-2 text-[13px] text-text-1 shadow-overlay backdrop-blur-md"
            >
              <Icon className={`h-4 w-4 shrink-0 ${iconColor}`} strokeWidth={1.75} />
              <span className="max-w-[380px] truncate">{t.message}</span>
              {t.onUndo && (
                <button
                  type="button"
                  onClick={() => {
                    t.onUndo?.()
                    dismiss(t.id)
                  }}
                  className="ml-1 inline-flex items-center gap-1 rounded-full border border-accent/30 bg-accent-soft px-2.5 py-0.5 text-[12px] font-medium text-accent transition-colors hover:bg-accent/20"
                >
                  <RotateCcw className="h-3 w-3" strokeWidth={1.75} />
                  {t.undoLabel || '撤销'}
                </button>
              )}
              <button
                type="button"
                onClick={() => dismiss(t.id)}
                className="ml-0.5 rounded-full p-0.5 text-text-3 transition-colors hover:text-text-1"
              >
                <X className="h-3.5 w-3.5" strokeWidth={1.75} />
              </button>
              {t.onUndo && (
                <motion.span
                  initial={{ scaleX: 1 }}
                  animate={{ scaleX: 0 }}
                  transition={{ duration: (t.durationMs ?? 5000) / 1000, ease: 'linear' }}
                  className="absolute bottom-0 left-0 h-[2px] w-full origin-left bg-accent/60"
                />
              )}
            </motion.div>
          )
        })}
      </AnimatePresence>
    </div>
  )
}
