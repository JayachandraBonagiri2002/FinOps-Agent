import { useState, useRef, useEffect, useCallback, forwardRef, useImperativeHandle } from 'react'
import ReactMarkdown from 'react-markdown'
import { motion, AnimatePresence, useReducedMotion } from 'framer-motion'
import {
  Scan, Trash2, Lightbulb, Stethoscope,
  ChevronDown, ChevronRight, Wrench, Bot, User,
  Sparkles, ArrowUp, Loader2, RotateCcw,
} from 'lucide-react'
import clsx from 'clsx'
import { apiFetch, rateLimitMessage } from '../lib/api'

const quickActions = [
  { icon: Scan, label: 'Full scan', message: 'Run a comprehensive FinOps scan across all my subscriptions' },
  { icon: Stethoscope, label: 'Investigate issue', message: 'A resource is having an issue — ask me which one and since when, then investigate it end to end (alerts, health, metrics, logs, recent changes) and give me the root cause with remediation steps' },
  { icon: Trash2, label: 'Find waste', message: 'Detect anomalies and find wasted resources I can clean up' },
  { icon: Lightbulb, label: 'Optimize', message: 'Give me optimization recommendations to reduce my Azure spend' },
]

const newConversationId = () =>
  (window.crypto?.randomUUID?.() || `conv-${Date.now()}-${Math.random().toString(36).slice(2)}`)

function TypingIndicator({ reducedMotion }) {
  // Long turns (incident investigations run 5-6 tools over 1-3 minutes) need
  // honest progress context — silent dots read as a hang and cause resends.
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setElapsed(s => s + 1), 1000)
    return () => clearInterval(t)
  }, [])

  const label = elapsed < 10
    ? 'Working…'
    : `Still working — Azure queries can take a few minutes… ${elapsed}s`

  return (
    // The ticking label is aria-hidden: a per-second mutation inside a live
    // region would make screen readers announce every tick. The static
    // aria-label carries the announced status instead.
    <div className="flex items-center gap-2.5 px-1 py-3" role="status" aria-label="The agent is working — this can take a few minutes">
      <span className="flex items-center gap-1.5" aria-hidden>
        {[0, 1, 2].map(i => (
          <motion.div
            key={i}
            className="w-2 h-2 rounded-full bg-accent"
            animate={reducedMotion ? { opacity: [0.4, 1, 0.4] } : { y: [0, -5, 0], opacity: [0.4, 1, 0.4] }}
            transition={{ duration: 1.0, repeat: Infinity, delay: i * 0.15 }}
          />
        ))}
      </span>
      <span className="text-[11px] text-text-muted tnum" aria-hidden>{label}</span>
    </div>
  )
}

function ToolCallsAccordion({ toolCalls }) {
  const [open, setOpen] = useState(false)
  if (!toolCalls || toolCalls.length === 0) return null

  return (
    <div className="mt-3 pt-3 border-t border-border-subtle">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex items-center gap-1.5 text-xs text-text-muted hover:text-text-secondary transition-colors duration-[var(--duration-fast)] rounded"
      >
        <Wrench size={12} aria-hidden />
        <span>{toolCalls.length} tool{toolCalls.length > 1 ? 's' : ''} used</span>
        {open ? <ChevronDown size={12} aria-hidden /> : <ChevronRight size={12} aria-hidden />}
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.15 }}
            className="overflow-hidden"
          >
            <ol className="mt-2 space-y-1 pl-2 border-l-2 border-accent/30 ml-1 list-none">
              {toolCalls.map((tc, i) => (
                <li key={i} className="pl-3 py-1">
                  <span className="text-xs font-mono text-accent">{tc.tool}</span>
                  <span className="text-[10px] text-text-muted ml-2">step {tc.iteration}</span>
                </li>
              ))}
            </ol>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

function MessageBubble({ message, isLast, reducedMotion }) {
  const isUser = message.role === 'user'

  return (
    <motion.div
      initial={isLast && !reducedMotion ? { opacity: 0, y: 8 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: 'easeOut' }}
      className="w-full"
    >
      <div className={clsx('flex gap-3', isUser && 'flex-row-reverse')}>
        <div
          aria-hidden
          className={clsx(
            'w-8 h-8 rounded-full flex items-center justify-center shrink-0 mt-0.5',
            isUser ? 'bg-accent/15 border border-accent/20' : 'bg-surface-3 border border-border-subtle',
          )}
        >
          {isUser ? <User size={14} className="text-accent" /> : <Bot size={14} className="text-text-muted" />}
        </div>
        <div className={clsx(
          'min-w-0 rounded-[var(--radius-lg)] px-4 py-3',
          isUser
            ? 'bg-accent/8 border border-accent/20 max-w-[85%] sm:max-w-[75%]'
            : 'bg-surface-1 border border-border-subtle flex-1',
        )}>
          <span className="sr-only">{isUser ? 'You said:' : 'Agent replied:'}</span>
          {isUser ? (
            <p className="text-sm text-text-primary leading-relaxed whitespace-pre-wrap break-words">{message.content}</p>
          ) : (
            <div className="message-content text-text-secondary">
              <ReactMarkdown>{message.content}</ReactMarkdown>
            </div>
          )}
          {!isUser && message.tool_calls && <ToolCallsAccordion toolCalls={message.tool_calls} />}
        </div>
      </div>
    </motion.div>
  )
}

const ChatPanel = forwardRef(function ChatPanel(_props, ref) {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [lastFailed, setLastFailed] = useState(null)
  const scrollRef = useRef(null)
  const textareaRef = useRef(null)
  const conversationIdRef = useRef(newConversationId())
  const reducedMotion = useReducedMotion()

  useImperativeHandle(ref, () => ({
    resetChat() {
      setMessages([])
      setInput('')
      setError(null)
      setLastFailed(null)
      setLoading(false)
      apiFetch('/api/conversation/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ conversation_id: conversationIdRef.current }),
      }).catch(() => {})
      conversationIdRef.current = newConversationId()
    }
  }))

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTo({
        top: scrollRef.current.scrollHeight,
        behavior: reducedMotion ? 'auto' : 'smooth',
      })
    }
  }, [messages, loading, reducedMotion])

  const resizeTextarea = useCallback(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
      textareaRef.current.style.height = Math.min(textareaRef.current.scrollHeight, 160) + 'px'
    }
  }, [])

  const sendMessage = useCallback(async (text) => {
    const msg = text || input.trim()
    if (!msg || loading) return

    setInput('')
    setError(null)
    setLastFailed(null)
    setMessages(prev => [...prev, { role: 'user', content: msg }])
    setLoading(true)

    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
    }

    try {
      const res = await apiFetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: msg, conversation_id: conversationIdRef.current }),
      })

      if (res.status === 429) {
        // Either our own backend limit (Retry-After set) or Azure throttling
        setError(rateLimitMessage(res))
        setLastFailed(msg)
        setLoading(false)
        return
      }
      if (res.status === 401) {
        // apiFetch already broadcast the event — the app is flipping to Login
        setError('Your session expired — taking you to sign-in…')
        setLoading(false)
        return
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || `The server returned ${res.status}`)
      }

      const data = await res.json()
      setMessages(prev => [...prev, {
        role: 'assistant',
        content: data.response,
        tool_calls: data.tool_calls,
      }])
    } catch (e) {
      setError(e.message || 'Could not reach the backend.')
      setLastFailed(msg)
    } finally {
      setLoading(false)
    }
  }, [input, loading])

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage()
    }
  }

  const isEmpty = messages.length === 0

  return (
    <>
      {/* Scrollable messages area */}
      <div
        ref={scrollRef}
        style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}
      >
        {isEmpty ? (
          <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
            <div style={{ textAlign: 'center', width: '100%', maxWidth: 560 }}>
              <div className="w-14 h-14 rounded-[var(--radius-lg)] bg-accent/10 border border-accent/20 flex items-center justify-center mx-auto mb-5">
                <Sparkles size={26} className="text-accent" aria-hidden />
              </div>
              <h1 className="text-xl sm:text-2xl font-bold text-text-primary mb-2 tracking-tight">FinOps Copilot</h1>
              <p className="text-text-muted text-sm mb-8 max-w-sm mx-auto leading-relaxed">
                Ask anything about your Azure costs, resource health, incidents, and optimizations.
              </p>
              <div className="grid grid-cols-1 min-[420px]:grid-cols-2 gap-3 max-w-md mx-auto">
                {quickActions.map((action) => {
                  const Icon = action.icon
                  return (
                    <button
                      key={action.label}
                      onClick={() => sendMessage(action.message)}
                      className={clsx(
                        'flex items-center gap-2.5 p-3.5 min-h-[48px] rounded-[var(--radius-md)] border border-border-subtle bg-surface-1 text-left group',
                        'transition-colors duration-[var(--duration-fast)]',
                        'hover:bg-surface-2 hover:border-accent/30 active:scale-[0.98]',
                      )}
                    >
                      <Icon size={16} className="text-text-muted group-hover:text-accent shrink-0 transition-colors duration-[var(--duration-fast)]" aria-hidden />
                      <span className="text-sm text-text-secondary group-hover:text-text-primary transition-colors duration-[var(--duration-fast)]">{action.label}</span>
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        ) : (
          <div style={{ padding: '24px 16px 16px', maxWidth: 860, margin: '0 auto' }} className="sm:px-6">
            {/* New assistant replies are announced to screen readers */}
            <div className="space-y-5" aria-live="polite">
              {messages.map((msg, i) => (
                <MessageBubble key={i} message={msg} isLast={i === messages.length - 1} reducedMotion={reducedMotion} />
              ))}
              {loading && (
                <div className="flex gap-3">
                  <div className="w-8 h-8 rounded-full bg-surface-3 border border-border-subtle flex items-center justify-center shrink-0" aria-hidden>
                    <Bot size={14} className="text-text-muted" />
                  </div>
                  <TypingIndicator reducedMotion={reducedMotion} />
                </div>
              )}
              {error && (
                <div role="alert" className="flex flex-wrap items-center gap-3 bg-danger/10 border border-danger/20 rounded-[var(--radius-md)] px-4 py-3 text-sm text-danger">
                  <span className="flex-1 min-w-[200px]">{error}</span>
                  {lastFailed && (
                    <button
                      onClick={() => { setMessages(prev => prev.slice(0, -1)); sendMessage(lastFailed) }}
                      className="inline-flex items-center gap-1.5 text-xs font-medium px-3 h-8 rounded-[var(--radius-sm)] border border-danger/30 hover:bg-danger/15 transition-colors duration-[var(--duration-fast)]"
                    >
                      <RotateCcw size={11} aria-hidden /> Retry
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Input bar — pinned to bottom */}
      <div
        className="glass-panel border-t border-border-subtle"
        style={{ flexShrink: 0, padding: '12px 16px 16px' }}
      >
        <div style={{ maxWidth: 860, margin: '0 auto' }}>
          <div className={clsx(
            'flex items-end gap-2 sm:gap-3 bg-surface-1 border border-border rounded-[var(--radius-lg)] px-3 sm:px-4 py-2.5',
            'focus-within:border-accent/50 focus-within:shadow-[0_0_0_3px_rgba(96,165,250,0.08)]',
            'transition-[border-color,box-shadow] duration-[var(--duration-fast)]',
          )}>
            <label htmlFor="chat-input" className="sr-only">Message the FinOps agent</label>
            <textarea
              id="chat-input"
              ref={textareaRef}
              value={input}
              onChange={(e) => { setInput(e.target.value); resizeTextarea() }}
              onKeyDown={handleKeyDown}
              disabled={loading}
              placeholder="Ask about costs, incidents, resources, or optimizations…"
              rows={1}
              className={clsx(
                'flex-1 bg-transparent text-sm text-text-primary placeholder-text-muted outline-none resize-none leading-relaxed py-1.5',
                loading && 'opacity-50 cursor-not-allowed',
              )}
              style={{ minHeight: 24, maxHeight: 160 }}
            />
            <button
              onClick={() => sendMessage()}
              disabled={!input.trim() || loading}
              aria-label={loading ? 'Waiting for the agent' : 'Send message'}
              className={clsx(
                'shrink-0 w-10 h-10 sm:w-11 sm:h-11 rounded-[var(--radius-md)] flex items-center justify-center',
                'transition-[background-color,transform] duration-[var(--duration-fast)]',
                input.trim() && !loading
                  ? 'bg-accent text-surface-0 hover:bg-accent-muted hover:text-white active:scale-95 shadow-raise'
                  : 'bg-surface-3 text-text-muted cursor-not-allowed',
              )}
            >
              {loading ? (
                <Loader2 size={16} className="animate-spin" aria-hidden />
              ) : (
                <ArrowUp size={16} aria-hidden />
              )}
            </button>
          </div>
          <p className="text-[10px] text-text-muted text-center mt-2 opacity-60 hidden sm:block">
            Enter to send · Shift+Enter for a new line
          </p>
        </div>
      </div>
    </>
  )
})

export default ChatPanel
