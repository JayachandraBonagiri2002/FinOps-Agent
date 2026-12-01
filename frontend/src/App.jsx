import { useState, useCallback, useRef, useEffect } from 'react'
import { Dialog, DialogBackdrop, DialogPanel } from '@headlessui/react'
import { Loader2, Menu, Zap } from 'lucide-react'
import Sidebar from './components/Sidebar'
import ChatPanel from './components/ChatPanel'
import Dashboard from './components/Dashboard'
import Approvals from './components/Approvals'
import Reports from './components/Reports'
import Usage from './components/Usage'
import Login from './components/Login'
import { ToastProvider, IconButton } from './components/ui'

const VIEW_TITLES = { chat: 'Chat', dashboard: 'Dashboard', approvals: 'Approvals', reports: 'Reports', usage: 'Usage' }

function App() {
  const [activeView, setActiveView] = useState('chat')
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [auth, setAuth] = useState(null) // null = loading
  const [authReason, setAuthReason] = useState(null) // 'expired' after a 401 flip
  const chatRef = useRef(null)

  const fetchAuth = useCallback(() => {
    fetch('/api/auth/me')
      .then(r => r.ok ? r.json() : null)
      .then(d => setAuth(d || { auth_enabled: false, authenticated: true }))
      .catch(() => setAuth({ auth_enabled: false, authenticated: true }))
  }, [])

  useEffect(() => { fetchAuth() }, [fetchAuth])

  // Any API call anywhere returning 401 flips the app back to Login
  useEffect(() => {
    const onUnauthorized = () => {
      setAuthReason('expired')
      setAuth(prev => (prev?.auth_enabled ? { ...prev, authenticated: false } : prev))
    }
    window.addEventListener('finops:unauthorized', onUnauthorized)
    return () => window.removeEventListener('finops:unauthorized', onUnauthorized)
  }, [])

  const handleNavigate = useCallback((view) => {
    setActiveView(view)
    setMobileNavOpen(false)
  }, [])

  const handleNewChat = useCallback(() => {
    if (chatRef.current) chatRef.current.resetChat()
    handleNavigate('chat')
  }, [handleNavigate])

  if (auth === null) {
    return (
      <div style={{ position: 'fixed', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--color-surface-0)' }}>
        <Loader2 size={22} className="text-accent animate-spin" aria-label="Loading" />
      </div>
    )
  }

  if (auth.auth_enabled && !auth.authenticated) {
    return <Login reason={authReason} />
  }

  const sidebarProps = {
    activeView,
    setActiveView: handleNavigate,
    onNewChat: handleNewChat,
    auth,
    onAuthChange: fetchAuth,
  }

  return (
    <ToastProvider>
      <div
        id="app-shell"
        style={{
          position: 'fixed',
          inset: 0,
          display: 'flex',
          overflow: 'hidden',
          background: 'var(--color-surface-0)',
        }}
      >
        {/* Desktop sidebar */}
        <div className="hidden lg:flex h-full">
          <Sidebar
            {...sidebarProps}
            isOpen={sidebarOpen}
            onToggle={() => setSidebarOpen(!sidebarOpen)}
          />
        </div>

        {/* Mobile nav drawer */}
        <Dialog open={mobileNavOpen} onClose={() => setMobileNavOpen(false)} className="relative z-50 lg:hidden">
          <DialogBackdrop
            transition
            className="fixed inset-0 bg-black/60 duration-[var(--duration-base)] data-closed:opacity-0"
          />
          <DialogPanel
            transition
            className="fixed inset-y-0 left-0 w-[280px] max-w-[85vw] duration-[var(--duration-slow)] ease-[var(--ease-out-quart)] data-closed:-translate-x-full"
          >
            <Sidebar {...sidebarProps} isOpen variant="mobile" onToggle={() => setMobileNavOpen(false)} />
          </DialogPanel>
        </Dialog>

        <div className="flex-1 min-w-0 h-full flex flex-col">
          {/* Mobile top bar */}
          <header className="lg:hidden flex items-center gap-2 h-14 px-3 border-b border-border-subtle bg-surface-0 shrink-0">
            <IconButton label="Open navigation" icon={Menu} onClick={() => setMobileNavOpen(true)} />
            <div className="flex items-center gap-2 min-w-0">
              <div className="w-6 h-6 rounded-[var(--radius-sm)] bg-accent/15 border border-accent/20 flex items-center justify-center shrink-0">
                <Zap size={12} className="text-accent" aria-hidden />
              </div>
              <span className="text-sm font-semibold truncate">{VIEW_TITLES[activeView]}</span>
            </div>
          </header>

          <main className="flex-1 min-h-0 relative" aria-label={VIEW_TITLES[activeView]}>
            <div
              id="view-chat"
              style={{
                position: 'absolute',
                inset: 0,
                display: activeView === 'chat' ? 'flex' : 'none',
                flexDirection: 'column',
              }}
            >
              <ChatPanel ref={chatRef} />
            </div>

            <div
              id="view-dashboard"
              style={{
                position: 'absolute',
                inset: 0,
                display: activeView === 'dashboard' ? 'block' : 'none',
                overflowY: 'auto',
              }}
            >
              <Dashboard active={activeView === 'dashboard'} />
            </div>

            <div
              id="view-approvals"
              style={{
                position: 'absolute',
                inset: 0,
                display: activeView === 'approvals' ? 'block' : 'none',
                overflowY: 'auto',
              }}
            >
              <Approvals />
            </div>

            <div
              id="view-reports"
              style={{
                position: 'absolute',
                inset: 0,
                display: activeView === 'reports' ? 'block' : 'none',
                overflowY: 'auto',
              }}
            >
              <Reports active={activeView === 'reports'} />
            </div>

            {auth?.is_admin && (
              <div
                id="view-usage"
                style={{
                  position: 'absolute',
                  inset: 0,
                  display: activeView === 'usage' ? 'block' : 'none',
                  overflowY: 'auto',
                }}
              >
                <Usage active={activeView === 'usage'} />
              </div>
            )}
          </main>
        </div>
      </div>
    </ToastProvider>
  )
}

export default App
