import { useState, useEffect } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import {
  MessageSquare, LayoutDashboard, ShieldCheck, FileText, BarChart3,
  PanelLeftClose, PanelLeft, Plus, Zap, Activity,
  CircleDot, LogOut, User, X,
} from 'lucide-react'
import clsx from 'clsx'
import { IconButton, Select } from './ui'
import { useToast } from '../lib/toast'
import { apiFetch } from '../lib/api'

const navItems = [
  { id: 'chat', label: 'Chat', icon: MessageSquare },
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'approvals', label: 'Approvals', icon: ShieldCheck },
  { id: 'reports', label: 'Reports', icon: FileText },
  // Admin-only (FINOPS_ADMIN_UPNS); server re-checks — this only hides the nav
  { id: 'usage', label: 'Usage', icon: BarChart3, adminOnly: true },
]

export default function Sidebar({
  activeView, setActiveView, isOpen, onToggle, onNewChat,
  auth, onAuthChange, variant = 'desktop',
}) {
  const [status, setStatus] = useState({ live_mode: false, tool_calls_count: 0, pending_approvals: 0 })
  const [switching, setSwitching] = useState(false)
  const toast = useToast()
  const reducedMotion = useReducedMotion()

  const isMobile = variant === 'mobile'
  const isEntra = auth?.auth_enabled && auth?.authenticated
  const expanded = isOpen || isMobile

  useEffect(() => {
    const fetchStatus = () => {
      apiFetch('/api/status')
        .then(r => r.ok ? r.json() : null)
        .then(d => d && setStatus(d))
        .catch(() => {})
    }
    fetchStatus()
    const interval = setInterval(fetchStatus, 8000)
    return () => clearInterval(interval)
  }, [])

  const handleSubscriptionChange = async (value) => {
    setSwitching(true)
    try {
      // apiFetch adds the X-Requested-With header the backend now requires
      // on cookie-authenticated writes (this endpoint is NOT CSRF-exempt)
      const res = await apiFetch('/api/auth/subscription', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ subscription: value }),
      })
      if (res.ok) {
        if (onAuthChange) onAuthChange()
        toast('success', 'Subscription scope changed', value === 'all' ? 'Now covering all your subscriptions' : `Scoped to ${value}`)
      } else {
        const err = await res.json().catch(() => ({}))
        toast('error', 'Could not switch subscription', err.detail)
      }
    } catch {
      toast('error', 'Could not switch subscription', 'The backend is unreachable.')
    } finally {
      setSwitching(false)
    }
  }

  const handleLogout = async () => {
    try { await apiFetch('/api/auth/logout', { method: 'POST' }) } catch { /* redirect anyway */ }
    window.location.href = '/'
  }

  return (
    <aside
      aria-label="Primary navigation"
      style={{
        width: isMobile ? '100%' : isOpen ? 240 : 64,
        minWidth: isMobile ? undefined : isOpen ? 240 : 64,
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        borderRight: '1px solid var(--color-border-subtle)',
        background: '#09090b',
        transition: reducedMotion ? 'none' : 'width 0.25s var(--ease-out-quart), min-width 0.25s var(--ease-out-quart)',
        overflow: 'hidden',
      }}
    >
      {/* Header */}
      <div style={{ height: 56, display: 'flex', alignItems: 'center', padding: '0 12px', gap: 8, borderBottom: '1px solid var(--color-border-subtle)', flexShrink: 0 }}>
        {expanded && (
          <div className="flex items-center gap-2.5 flex-1 min-w-0">
            <div className="w-7 h-7 rounded-[var(--radius-md)] bg-accent/15 border border-accent/20 flex items-center justify-center shrink-0">
              <Zap size={14} className="text-accent" aria-hidden />
            </div>
            <span className="text-sm font-semibold truncate text-text-primary">FinOps Copilot</span>
          </div>
        )}
        <IconButton
          label={isMobile ? 'Close navigation' : isOpen ? 'Collapse sidebar' : 'Expand sidebar'}
          icon={isMobile ? X : isOpen ? PanelLeftClose : PanelLeft}
          onClick={onToggle}
          className={clsx('w-8 h-8', !expanded && 'mx-auto')}
        />
      </div>

      {/* New Chat */}
      <div style={{ padding: '10px 10px 6px' }}>
        <button
          onClick={onNewChat}
          title={!expanded ? 'New chat' : undefined}
          className={clsx(
            'w-full flex items-center gap-2 rounded-[var(--radius-md)] border border-accent/20 bg-accent/5 text-xs font-medium',
            'transition-colors duration-[var(--duration-fast)]',
            'hover:bg-accent/10 hover:border-accent/40 active:scale-[0.98]',
            expanded ? 'px-3 h-10' : 'justify-center h-10',
          )}
        >
          <Plus size={14} className="text-accent shrink-0" aria-hidden />
          {expanded ? <span className="text-accent">New chat</span> : <span className="sr-only">New chat</span>}
        </button>
      </div>

      {/* Nav */}
      <nav style={{ flex: 1, padding: '8px 10px', overflowY: 'auto' }} aria-label="Views">
        <ul className="space-y-1 list-none">
          {navItems.filter(item => !item.adminOnly || auth?.is_admin).map(item => {
            const active = activeView === item.id
            const Icon = item.icon
            const badge = item.id === 'approvals' && status.pending_approvals > 0

            return (
              <li key={item.id}>
                <button
                  onClick={() => setActiveView(item.id)}
                  aria-current={active ? 'page' : undefined}
                  title={!expanded ? item.label : undefined}
                  className={clsx(
                    'w-full flex items-center gap-2.5 rounded-[var(--radius-md)] relative h-10',
                    'transition-colors duration-[var(--duration-fast)]',
                    expanded ? 'px-3' : 'justify-center',
                    active
                      ? 'bg-accent/10 text-accent'
                      : 'text-text-secondary hover:text-text-primary hover:bg-surface-2',
                  )}
                >
                  {active && (
                    <motion.div
                      layoutId={isMobile ? 'sidebar-indicator-mobile' : 'sidebar-indicator'}
                      className="absolute left-0 top-1/2 -translate-y-1/2 w-[3px] h-5 rounded-r-full bg-accent"
                      transition={reducedMotion ? { duration: 0 } : { type: 'spring', stiffness: 500, damping: 30 }}
                      aria-hidden
                    />
                  )}
                  <Icon size={16} className="shrink-0" aria-hidden />
                  {expanded ? (
                    <span className="text-xs font-medium">{item.label}</span>
                  ) : (
                    <span className="sr-only">{item.label}</span>
                  )}
                  {badge && (
                    <span
                      aria-label={`${status.pending_approvals} pending approvals`}
                      className={clsx(
                        'flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded-full bg-warning text-surface-0 text-[10px] font-bold',
                        expanded ? 'ml-auto' : 'absolute top-1 right-1',
                      )}
                    >
                      {status.pending_approvals}
                    </span>
                  )}
                </button>
              </li>
            )
          })}
        </ul>
      </nav>

      {/* Footer */}
      <div style={{ padding: '0 10px 12px', flexShrink: 0 }}>
        {/* Subscription switcher — scoped to what the signed-in user can access */}
        {isEntra && expanded && (
          <div className="mb-1.5 px-3 py-2.5 rounded-[var(--radius-md)] bg-surface-2/50 border border-border-subtle">
            <Select
              label="Subscription scope"
              id="subscription-select"
              value={auth.selected_subscription || 'all'}
              onChange={(e) => handleSubscriptionChange(e.target.value)}
              disabled={switching}
            >
              <option value="all">All my subscriptions ({auth.subscriptions?.length || 0})</option>
              {(auth.subscriptions || []).map(s => (
                <option key={s.id} value={s.name}>{s.name}</option>
              ))}
            </Select>
          </div>
        )}

        {/* Signed-in user */}
        {isEntra && (
          <div className={clsx(
            'flex items-center gap-2 rounded-[var(--radius-md)] bg-surface-2/50 border border-border-subtle mb-1.5',
            expanded ? 'px-3 py-2.5' : 'justify-center py-2.5',
          )}>
            <div className="w-6 h-6 rounded-full bg-accent/15 border border-accent/20 flex items-center justify-center shrink-0" title={!expanded ? auth.upn : undefined}>
              <User size={11} className="text-accent" aria-hidden />
            </div>
            {expanded && (
              <>
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] text-text-primary font-medium truncate">{auth.name || auth.upn}</p>
                  <p className="text-[10px] text-text-muted truncate">{auth.upn}</p>
                </div>
                <IconButton
                  label="Sign out"
                  icon={LogOut}
                  size={12}
                  onClick={handleLogout}
                  className="w-8 h-8 hover:text-danger"
                />
              </>
            )}
          </div>
        )}

        <div className={clsx(
          'flex items-center gap-2 rounded-[var(--radius-md)] bg-surface-2/50 border border-border-subtle',
          expanded ? 'px-3 py-2.5' : 'justify-center py-2.5',
        )}>
          <CircleDot
            size={8}
            className={clsx('shrink-0', status.live_mode ? 'text-success status-pulse' : 'text-warning')}
            aria-hidden
          />
          {expanded ? (
            <span className="text-[11px] text-text-muted font-medium">
              {status.live_mode ? 'Live Azure' : 'Demo mode'}
            </span>
          ) : (
            <span className="sr-only">{status.live_mode ? 'Live Azure connection' : 'Demo mode'}</span>
          )}
        </div>
        {expanded && status.tool_calls_count > 0 && (
          <div className="flex items-center gap-2 px-3 py-2 mt-1.5 rounded-[var(--radius-md)] bg-surface-2/50 border border-border-subtle">
            <Activity size={10} className="text-accent shrink-0" aria-hidden />
            <span className="text-[10px] text-text-muted tnum">{status.tool_calls_count} API calls this session</span>
          </div>
        )}
      </div>
    </aside>
  )
}
