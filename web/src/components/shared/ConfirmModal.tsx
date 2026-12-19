import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, X } from 'lucide-react'

interface ConfirmModalProps {
  open: boolean
  title: string
  description: string
  affectedLabel?: string
  confirmText?: string
  cancelText?: string
  danger?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function ConfirmModal({
  open,
  title,
  description,
  affectedLabel,
  confirmText = '确认',
  cancelText = '取消',
  danger = true,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-[90] flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm"
          onClick={onCancel}
        >
          <motion.div
            initial={{ opacity: 0, y: 12, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.98 }}
            transition={{ duration: 0.2, ease: [0.2, 0.8, 0.2, 1] }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[420px] rounded-[12px] border border-border-strong bg-surface p-5 shadow-overlay"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <span
                  className={`flex h-8 w-8 items-center justify-center rounded-lg border ${
                    danger
                      ? 'border-warn/30 bg-warn-soft text-warn'
                      : 'border-primary/30 bg-primary-soft text-primary'
                  }`}
                >
                  <AlertTriangle className="h-4 w-4" strokeWidth={1.75} />
                </span>
                <h3 className="text-[15px] font-semibold text-text-1">{title}</h3>
              </div>
              <button
                type="button"
                onClick={onCancel}
                className="rounded-md p-1 text-text-3 transition-colors hover:bg-white/[0.06] hover:text-text-1"
              >
                <X className="h-4 w-4" strokeWidth={1.75} />
              </button>
            </div>

            <p className="mt-3 text-[13px] leading-relaxed text-text-2">{description}</p>

            {affectedLabel && (
              <div className="mt-3 rounded-lg border border-border bg-bg px-3 py-2 text-[12px] text-text-2 tabular-nums">
                影响范围：<span className="font-medium text-text-1">{affectedLabel}</span>
              </div>
            )}

            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={onCancel}
                className="rounded-lg border border-border px-3.5 py-1.5 text-[13px] font-medium text-text-2 transition-colors hover:bg-surface-2 hover:text-text-1"
              >
                {cancelText}
              </button>
              <button
                type="button"
                onClick={onConfirm}
                className={`rounded-lg px-3.5 py-1.5 text-[13px] font-medium text-white transition-opacity hover:opacity-90 ${
                  danger ? 'bg-warn' : 'bg-primary'
                }`}
              >
                {confirmText}
              </button>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
