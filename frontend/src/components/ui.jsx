/**
 * UI primitives — the design system in code.
 * Every interactive component supports default / hover / focus-visible /
 * active / disabled / loading states. Radii, shadows and motion come from
 * the tokens in index.css. Modals use Headless UI for focus management.
 */
import { useCallback, useEffect, useState } from 'react'
import { Dialog, DialogBackdrop, DialogPanel, DialogTitle } from '@headlessui/react'
import { ToastContext } from '../lib/toast'
import {
  Loader2, CheckCircle2, AlertTriangle, XCircle, Info, X,
} from 'lucide-react'
import clsx from 'clsx'

/* ----------------------------------------------------------------- Button */

const BUTTON_VARIANTS = {
  primary:
    'bg-accent text-surface-0 font-semibold hover:bg-accent-muted hover:text-white shadow-raise',
  secondary:
    'bg-surface-2 text-text-primary border border-border hover:bg-surface-3 hover:border-surface-4',
  ghost:
    'text-text-secondary hover:text-text-primary hover:bg-surface-2',
  danger:
    'bg-danger/10 text-danger border border-danger/25 hover:bg-danger/20 hover:border-danger/40',
  success:
    'bg-success/10 text-success border border-success/25 hover:bg-success/20 hover:border-success/40',
}

const BUTTON_SIZES = {
  sm: 'h-8 px-3 text-xs gap-1.5',
  md: 'h-10 px-4 text-sm gap-2',
  lg: 'h-11 px-5 text-sm gap-2', // 44px — primary touch target
}

export function Button({
  variant = 'secondary', size = 'md', loading = false, disabled,
  icon: Icon, children, className, ...props
}) {
  return (
    <button
      disabled={disabled || loading}
      className={clsx(
        'inline-flex items-center justify-center rounded-[var(--radius-md)] font-medium select-none',
        'transition-[background-color,border-color,color,transform] duration-[var(--duration-fast)]',
        'active:scale-[0.98] disabled:opacity-50 disabled:pointer-events-none',
        BUTTON_VARIANTS[variant], BUTTON_SIZES[size], className,
      )}
      {...props}
    >
      {loading
        ? <Loader2 size={size === 'sm' ? 13 : 15} className="animate-spin" aria-hidden />
        : Icon && <Icon size={size === 'sm' ? 13 : 15} aria-hidden />}
      {children}
    </button>
  )
}

/** Icon-only button. `label` is mandatory — it is the accessible name. */
export function IconButton({ label, icon: Icon, size = 16, className, active, ...props }) {
  return (
    <button
      aria-label={label}
      title={label}
      className={clsx(
        'inline-flex items-center justify-center w-9 h-9 rounded-[var(--radius-md)] shrink-0',
        'transition-colors duration-[var(--duration-fast)] active:scale-[0.96]',
        active
          ? 'bg-accent/10 text-accent'
          : 'text-text-muted hover:text-text-primary hover:bg-surface-2',
        className,
      )}
      {...props}
    >
      <Icon size={size} aria-hidden />
    </button>
  )
}

/* ------------------------------------------------------------------- Card */

export function Card({ as: Tag = 'div', className, children, ...props }) {
  return (
    <Tag
      className={clsx(
        'bg-surface-1 border border-border-subtle rounded-[var(--radius-lg)]',
        className,
      )}
      {...props}
    >
      {children}
    </Tag>
  )
}

/* ------------------------------------------------------------------ Badge */

const BADGE_TONES = {
  neutral: 'bg-surface-2 text-text-secondary border-border-subtle',
  accent: 'bg-accent/10 text-accent border-accent/20',
  success: 'bg-success/10 text-success border-success/20',
  warning: 'bg-warning/10 text-warning border-warning/20',
  danger: 'bg-danger/10 text-danger border-danger/20',
}

export function Badge({ tone = 'neutral', icon: Icon, children, className }) {
  return (
    <span className={clsx(
      'inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-semibold',
      BADGE_TONES[tone], className,
    )}>
      {Icon && <Icon size={10} aria-hidden />}
      {children}
    </span>
  )
}

/* ------------------------------------------------------------- Skeletons */

export function Skeleton({ className }) {
  return <div aria-hidden className={clsx('animate-shimmer rounded-[var(--radius-sm)]', className)} />
}

/* ------------------------------------------------------------ EmptyState */

export function EmptyState({ icon: Icon, tone = 'neutral', title, description, action }) {
  const toneCls = {
    neutral: 'bg-surface-2 text-text-muted border-border-subtle',
    success: 'bg-success/10 text-success border-success/20',
    danger: 'bg-danger/10 text-danger border-danger/20',
  }[tone]
  return (
    <div className="text-center py-14 px-6">
      {Icon && (
        <div className={clsx('w-14 h-14 rounded-[var(--radius-lg)] border flex items-center justify-center mx-auto mb-4', toneCls)}>
          <Icon size={24} aria-hidden />
        </div>
      )}
      <h2 className="text-sm font-semibold text-text-primary mb-1">{title}</h2>
      {description && <p className="text-xs text-text-muted max-w-xs mx-auto leading-relaxed">{description}</p>}
      {action && <div className="mt-5 flex justify-center">{action}</div>}
    </div>
  )
}

/* ----------------------------------------------------------------- Modal */

export function Modal({ open, onClose, title, children, footer, size = 'md' }) {
  return (
    <Dialog open={open} onClose={onClose} className="relative z-50">
      <DialogBackdrop
        transition
        className="fixed inset-0 bg-black/60 backdrop-blur-[2px] duration-[var(--duration-base)] data-closed:opacity-0"
      />
      <div className="fixed inset-0 flex items-end sm:items-center justify-center p-0 sm:p-4">
        <DialogPanel
          transition
          className={clsx(
            'w-full bg-surface-1 border border-border rounded-t-[var(--radius-lg)] sm:rounded-[var(--radius-lg)]',
            'shadow-modal max-h-[85vh] flex flex-col',
            'duration-[var(--duration-base)] ease-[var(--ease-out-quart)]',
            'data-closed:opacity-0 data-closed:translate-y-4 sm:data-closed:translate-y-2 sm:data-closed:scale-[0.98]',
            size === 'sm' ? 'sm:max-w-sm' : size === 'lg' ? 'sm:max-w-2xl' : 'sm:max-w-md',
          )}
        >
          <div className="flex items-center justify-between px-5 pt-4 pb-3 border-b border-border-subtle shrink-0">
            <DialogTitle className="text-sm font-semibold text-text-primary">{title}</DialogTitle>
            <IconButton label="Close dialog" icon={X} size={14} onClick={onClose} className="w-8 h-8 -mr-1.5" />
          </div>
          <div className="px-5 py-4 overflow-y-auto">{children}</div>
          {footer && (
            <div className="flex items-center justify-end gap-2 px-5 py-3.5 border-t border-border-subtle shrink-0">
              {footer}
            </div>
          )}
        </DialogPanel>
      </div>
    </Dialog>
  )
}

/** Confirmation dialog for consequential actions. */
export function ConfirmDialog({
  open, onClose, onConfirm, title, description, detail,
  confirmLabel = 'Confirm', tone = 'primary', loading = false,
}) {
  return (
    <Modal
      open={open}
      onClose={loading ? () => {} : onClose}
      title={title}
      size="sm"
      footer={
        <>
          <Button variant="ghost" size="md" onClick={onClose} disabled={loading}>Cancel</Button>
          <Button
            variant={tone === 'danger' ? 'danger' : 'primary'}
            size="md"
            onClick={onConfirm}
            loading={loading}
            autoFocus
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <p className="text-sm text-text-secondary leading-relaxed">{description}</p>
      {detail && (
        <div className="mt-3 bg-surface-0 border border-border-subtle rounded-[var(--radius-md)] p-3 text-[11px] font-mono text-text-muted break-all leading-relaxed whitespace-pre-wrap">
          {detail}
        </div>
      )}
    </Modal>
  )
}

/* ----------------------------------------------------------------- Toast */

const TOAST_META = {
  success: { icon: CheckCircle2, cls: 'border-success/30 text-success' },
  error: { icon: XCircle, cls: 'border-danger/30 text-danger' },
  warning: { icon: AlertTriangle, cls: 'border-warning/30 text-warning' },
  info: { icon: Info, cls: 'border-accent/30 text-accent' },
}

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([])

  const dismiss = useCallback((id) => {
    setToasts(prev => prev.filter(t => t.id !== id))
  }, [])

  const push = useCallback((type, title, message) => {
    const id = Date.now() + Math.random()
    setToasts(prev => [...prev.slice(-3), { id, type, title, message }])
    return id
  }, [])

  return (
    <ToastContext.Provider value={push}>
      {children}
      {/* Screen readers announce new toasts; visually a bottom-right stack */}
      <div
        aria-live="polite"
        role="status"
        className="fixed bottom-4 right-4 left-4 sm:left-auto z-[60] flex flex-col gap-2 sm:w-[360px]"
      >
        {toasts.map(t => <Toast key={t.id} toast={t} onDismiss={dismiss} />)}
      </div>
    </ToastContext.Provider>
  )
}

function Toast({ toast, onDismiss }) {
  const { icon: Icon, cls } = TOAST_META[toast.type] || TOAST_META.info

  useEffect(() => {
    const ttl = toast.type === 'error' ? 8000 : 5000
    const timer = setTimeout(() => onDismiss(toast.id), ttl)
    return () => clearTimeout(timer)
  }, [toast, onDismiss])

  return (
    <div className={clsx(
      'flex items-start gap-2.5 bg-surface-2 border rounded-[var(--radius-md)] px-3.5 py-3 shadow-overlay',
      'animate-[fadeInUp_0.2s_ease-out]',
      cls,
    )}>
      <Icon size={15} className="shrink-0 mt-0.5" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-xs font-semibold text-text-primary">{toast.title}</p>
        {toast.message && <p className="text-[11px] text-text-secondary mt-0.5 leading-relaxed break-words">{toast.message}</p>}
      </div>
      <button
        aria-label="Dismiss notification"
        onClick={() => onDismiss(toast.id)}
        className="shrink-0 p-1 -m-1 rounded text-text-muted hover:text-text-primary transition-colors"
      >
        <X size={12} aria-hidden />
      </button>
    </div>
  )
}

/* ------------------------------------------------------------ Select ---- */

export function Select({ label, id, className, children, ...props }) {
  return (
    <div className={className}>
      {label && (
        <label htmlFor={id} className="block text-[10px] uppercase tracking-wider font-medium text-text-muted mb-1.5">
          {label}
        </label>
      )}
      <select
        id={id}
        className={clsx(
          'w-full h-9 bg-surface-1 border border-border rounded-[var(--radius-md)] px-2.5 text-xs text-text-primary',
          'outline-none focus:border-accent/60 hover:border-surface-4 transition-colors duration-[var(--duration-fast)]',
          'disabled:opacity-50 cursor-pointer appearance-none',
          'bg-[url("data:image/svg+xml;charset=utf-8,%3Csvg%20xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27%20width%3D%2710%27%20height%3D%276%27%20viewBox%3D%270%200%2010%206%27%3E%3Cpath%20d%3D%27M1%201l4%204%204-4%27%20stroke%3D%27%2371717a%27%20stroke-width%3D%271.5%27%20fill%3D%27none%27%20stroke-linecap%3D%27round%27%2F%3E%3C%2Fsvg%3E")] bg-no-repeat bg-[right_10px_center] pr-7',
        )}
        {...props}
      >
        {children}
      </select>
    </div>
  )
}
