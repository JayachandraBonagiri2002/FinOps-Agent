import { useMemo } from 'react'
import { Zap, AlertTriangle } from 'lucide-react'

// Official Microsoft logo (four squares)
function MicrosoftLogo({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 21 21" aria-hidden="true">
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  )
}

export default function Login({ reason }) {
  const loginError = useMemo(() => {
    const params = new URLSearchParams(window.location.search)
    return params.get('login_error')
  }, [])

  const notice = loginError
    || (reason === 'expired' ? 'Your session expired — please sign in again. Any pending approvals are safe.' : null)

  return (
    <div
      style={{
        position: 'fixed', inset: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'var(--color-surface-0)',
      }}
    >
      <div className="w-full max-w-sm mx-4 bg-surface-1 border border-border-subtle rounded-[var(--radius-lg)] p-8 text-center">
        <div className="w-14 h-14 rounded-[var(--radius-lg)] bg-accent/10 border border-accent/20 flex items-center justify-center mx-auto mb-5">
          <Zap size={26} className="text-accent" aria-hidden />
        </div>
        <h1 className="text-xl font-bold text-text-primary tracking-tight mb-1.5">FinOps Copilot</h1>
        <p className="text-xs text-text-muted mb-7 leading-relaxed">
          Sign in with your Microsoft account. You will only see the subscriptions
          and resources your Azure role already allows.
        </p>

        {notice && (
          <div className="flex items-start gap-2 bg-warning/10 border border-warning/20 rounded-[var(--radius-md)] px-3 py-2.5 mb-5 text-left" role="alert">
            <AlertTriangle size={14} className="text-warning shrink-0 mt-0.5" aria-hidden />
            <span className="text-[11px] text-warning leading-relaxed">{notice}</span>
          </div>
        )}

        <button
          onClick={() => { window.location.href = '/api/auth/login' }}
          className="w-full h-11 flex items-center justify-center gap-2.5 px-4 rounded-[var(--radius-md)] text-sm font-medium bg-surface-2 border border-border hover:bg-surface-3 hover:border-accent/40 active:scale-[0.98] transition-colors duration-[var(--duration-fast)] text-text-primary"
        >
          <MicrosoftLogo size={16} />
          Sign in with Microsoft
        </button>

        <p className="text-[10px] text-text-muted mt-5 opacity-60">
          Microsoft Entra ID &middot; your permissions are enforced by Azure RBAC
        </p>
      </div>
    </div>
  )
}
