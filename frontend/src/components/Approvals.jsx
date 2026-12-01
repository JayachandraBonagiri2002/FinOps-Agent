import { useState, useEffect, useCallback } from 'react'
import { motion, AnimatePresence, useReducedMotion } from 'framer-motion'
import {
  ShieldCheck, ShieldAlert, CheckCircle2, XCircle,
  Terminal, AlertTriangle, Clock, RefreshCw, WifiOff,
} from 'lucide-react'
import { Button, Badge, Card, Skeleton, EmptyState, ConfirmDialog, IconButton } from './ui'
import { useToast } from '../lib/toast'
import { apiFetch, rateLimitMessage } from '../lib/api'

const RISK_TONES = {
  HIGH: { tone: 'danger', icon: ShieldAlert },
  MEDIUM: { tone: 'warning', icon: AlertTriangle },
  LOW: { tone: 'success', icon: ShieldCheck },
}

function riskOf(level) {
  return RISK_TONES[level?.toUpperCase()] || RISK_TONES.MEDIUM
}

function timeAgo(iso) {
  if (!iso) return null
  const diff = Date.now() - new Date(iso).getTime()
  if (isNaN(diff)) return null
  const mins = Math.floor(diff / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  return `${Math.floor(hrs / 24)}d ago`
}

function prettyAction(action) {
  return (action || '').replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase())
}

function ApprovalCard({ approval, onDecide, reducedMotion }) {
  const { tone, icon } = riskOf(approval.risk_level)
  const requested = timeAgo(approval.requested_at)

  return (
    <motion.div
      layout={!reducedMotion}
      initial={reducedMotion ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={reducedMotion ? { opacity: 0 } : { opacity: 0, x: -20 }}
      transition={{ duration: 0.18, ease: 'easeOut' }}
    >
      <Card className="p-5 hover:border-border transition-colors duration-[var(--duration-fast)]">
        <div className="flex items-start justify-between gap-3 mb-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 mb-1.5 flex-wrap">
              <Badge tone={tone} icon={icon}>{(approval.risk_level || 'medium').toUpperCase()} RISK</Badge>
              <span className="text-[10px] text-text-muted flex items-center gap-1">
                <Clock size={9} aria-hidden /> {requested ? `Requested ${requested}` : 'Pending'}
              </span>
              {approval.requested_by && approval.requested_by !== 'local-cli-user' && (
                <span className="text-[10px] text-text-muted truncate max-w-[180px]" title={approval.requested_by}>
                  by {approval.requested_by}
                </span>
              )}
            </div>
            <h3 className="text-sm font-semibold text-text-primary">
              {prettyAction(approval.action)}
            </h3>
            <p className="text-xs text-text-secondary mt-0.5 truncate">{approval.resource_name}</p>
            {approval.subscription && (
              <p className="text-[10px] text-text-muted mt-0.5 truncate">Subscription: {approval.subscription}</p>
            )}
            {approval.resource_id && (
              <p className="text-[10px] text-text-muted mt-0.5 truncate font-mono" title={approval.resource_id}>
                {approval.resource_id}
              </p>
            )}
            {/* AI-stated reason: context for the approver, clearly labeled as
                model prose — the facts above (resource ID, action) are server-derived */}
            {approval.reason && (
              <p className="text-[11px] text-text-secondary mt-1.5 leading-relaxed break-words">
                <span className="text-text-muted font-medium">Reason (AI): </span>{approval.reason}
              </p>
            )}
            {/* Model-chosen parameters (new size, scope, tags…) must be VISIBLE
                to the approver — hidden parameters are unauditable */}
            {approval.parameters && Object.keys(approval.parameters).length > 0 && (
              <p className="text-[10px] text-text-secondary mt-1 font-mono break-all" title="Action parameters">
                {JSON.stringify(approval.parameters)}
              </p>
            )}
          </div>
        </div>

        {approval.az_command && (
          <div className="bg-surface-0 border border-border-subtle rounded-[var(--radius-md)] p-3 mb-3 overflow-x-auto">
            <div className="flex items-center gap-1.5 mb-1.5 text-text-muted">
              <Terminal size={10} aria-hidden />
              <span className="text-[9px] uppercase tracking-wider font-medium">Azure CLI equivalent</span>
            </div>
            <code className="text-[11px] font-mono text-accent/80 break-all leading-relaxed">{approval.az_command}</code>
          </div>
        )}

        <div className="flex items-center gap-2">
          <Button variant="success" size="md" icon={CheckCircle2} className="flex-1" onClick={() => onDecide(approval, 'approve')}>
            Approve
          </Button>
          <Button variant="danger" size="md" icon={XCircle} className="flex-1" onClick={() => onDecide(approval, 'reject')}>
            Reject
          </Button>
        </div>
      </Card>
    </motion.div>
  )
}

function ApprovalSkeleton() {
  return (
    <Card className="p-5" aria-hidden>
      <Skeleton className="h-5 w-24 rounded-full mb-3" />
      <Skeleton className="h-4 w-48 mb-2" />
      <Skeleton className="h-3 w-64 mb-4" />
      <div className="flex gap-2">
        <Skeleton className="h-10 flex-1" />
        <Skeleton className="h-10 flex-1" />
      </div>
    </Card>
  )
}

export default function Approvals() {
  const [approvals, setApprovals] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [pending, setPending] = useState(null)   // { approval, decision }
  const [acting, setActing] = useState(false)
  const toast = useToast()
  const reducedMotion = useReducedMotion()

  // load() performs no synchronous setState — all updates land after the await
  const load = useCallback(async () => {
    try {
      const res = await apiFetch('/api/approvals')
      if (!res.ok) throw new Error(`The server returned ${res.status}`)
      const d = await res.json()
      setApprovals(d.approvals || [])
      setError(null)
    } catch (e) {
      setError(e.message || 'Could not reach the backend')
    } finally {
      setLoading(false)
    }
  }, [])

  const reload = useCallback(() => { setLoading(true); setError(null); load() }, [load])

  // Fetch-on-mount + poll: state updates land after the await; no external store exists.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load()
    const interval = setInterval(load, 10000)
    return () => clearInterval(interval)
  }, [load])

  const confirmDecision = async () => {
    if (!pending) return
    const { approval, decision } = pending
    setActing(true)
    try {
      const res = await apiFetch('/api/approvals/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: approval.id, action: decision }),
      })
      // 429 carries its info in the Retry-After header — check before parsing
      if (res.status === 429) {
        toast('error', 'Slow down', rateLimitMessage(res))
        return
      }
      const body = await res.json().catch(() => ({}))

      if (res.ok) {
        setApprovals(prev => prev.filter(a => a.id !== approval.id))
        if (decision === 'approve') {
          const resultMsg = body?.result?.result || body?.result?.message || body?.result?.error
          const failed = body?.result?.error || body?.result?.status === 'failed'
          toast(
            failed ? 'error' : 'success',
            failed ? 'Action failed after approval' : `Approved: ${prettyAction(approval.action)}`,
            resultMsg,
          )
        } else {
          toast('info', 'Rejected', `${prettyAction(approval.action)} on ${approval.resource_name} was dismissed.`)
        }
      } else {
        toast('error', 'Could not resolve approval', body.detail || `Server returned ${res.status}`)
        load() // the queue may have changed underneath us
      }
    } catch {
      toast('error', 'Could not reach the backend', 'Check that the API server is running.')
    } finally {
      setActing(false)
      setPending(null)
    }
  }

  const pendingRisk = pending ? riskOf(pending.approval.risk_level) : null

  return (
    <div className="w-full max-w-[860px] mx-auto p-4 sm:p-6 lg:p-8">
      <div className="mb-6 flex items-start justify-between gap-3">
        <div>
          <h1 className="text-lg sm:text-xl font-bold text-text-primary tracking-tight flex items-center gap-2.5">
            <span className="w-9 h-9 rounded-[var(--radius-md)] bg-accent/10 border border-accent/20 flex items-center justify-center shrink-0">
              <ShieldCheck size={18} className="text-accent" aria-hidden />
            </span>
            Pending approvals
            {approvals.length > 0 && <Badge tone="warning">{approvals.length}</Badge>}
          </h1>
          <p className="text-[11px] text-text-muted mt-1.5 sm:ml-[46px]">
            Review risky actions before they run. Approved actions execute with your Azure permissions.
          </p>
        </div>
        <IconButton label="Refresh approvals" icon={RefreshCw} onClick={reload} />
      </div>

      {loading ? (
        <div className="space-y-3" aria-busy="true" aria-label="Loading approvals">
          <ApprovalSkeleton />
          <ApprovalSkeleton />
        </div>
      ) : error ? (
        <EmptyState
          icon={WifiOff}
          tone="danger"
          title="Couldn't load the approval queue"
          description={error}
          action={<Button variant="secondary" icon={RefreshCw} onClick={reload}>Try again</Button>}
        />
      ) : approvals.length === 0 ? (
        <EmptyState
          icon={CheckCircle2}
          tone="success"
          title="All clear"
          description="No pending approvals. When the agent proposes a risky action — like deleting a disk or granting a role — it will appear here for your review."
        />
      ) : (
        <div className="space-y-3">
          <AnimatePresence>
            {approvals.map((a) => (
              <ApprovalCard
                key={a.id}
                approval={a}
                reducedMotion={reducedMotion}
                onDecide={(approval, decision) => setPending({ approval, decision })}
              />
            ))}
          </AnimatePresence>
        </div>
      )}

      <ConfirmDialog
        open={pending !== null}
        onClose={() => !acting && setPending(null)}
        onConfirm={confirmDecision}
        loading={acting}
        tone={pending?.decision === 'approve' && pendingRisk?.tone === 'danger' ? 'danger' : pending?.decision === 'reject' ? 'primary' : 'danger'}
        title={pending?.decision === 'approve' ? 'Execute this action?' : 'Reject this action?'}
        confirmLabel={pending?.decision === 'approve' ? 'Approve & execute' : 'Reject'}
        description={
          pending?.decision === 'approve'
            ? `"${prettyAction(pending?.approval.action)}" will run immediately against ${pending?.approval.resource_name}${pending?.approval.subscription ? ` in ${pending.approval.subscription}` : ''}. This uses your Azure permissions and may not be reversible.`
            : `"${prettyAction(pending?.approval.action)}" on ${pending?.approval.resource_name} will be dismissed without executing.`
        }
        detail={pending?.decision === 'approve'
          ? [
              pending?.approval.resource_id || pending?.approval.az_command,
              pending?.approval.reason ? `Reason (AI): ${pending.approval.reason}` : null,
              pending?.approval.parameters && Object.keys(pending.approval.parameters).length > 0
                ? `parameters: ${JSON.stringify(pending.approval.parameters)}`
                : null,
            ].filter(Boolean).join('\n')
          : undefined}
      />
    </div>
  )
}
