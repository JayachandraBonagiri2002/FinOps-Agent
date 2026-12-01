import { useState, useEffect, useCallback } from 'react'
import { BarChart3, RefreshCw, WifiOff } from 'lucide-react'
import { Card, Button, Skeleton, EmptyState } from './ui'
import { apiFetch } from '../lib/api'

/** 100234 -> "100.2k", 1300000 -> "1.3M" — compact, like Jay asked: "Jay — 100k tokens" */
function formatTokens(n) {
  const v = Number(n) || 0
  if (v >= 1e6) return `${(v / 1e6).toFixed(1).replace(/\.0$/, '')}M`
  if (v >= 1e3) return `${(v / 1e3).toFixed(1).replace(/\.0$/, '')}k`
  return String(v)
}

const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString() : '—')

export default function Usage({ active = true }) {
  const [users, setUsers] = useState(null) // null = loading
  const [error, setError] = useState(null)
  const [refreshing, setRefreshing] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await apiFetch('/api/usage/tokens')
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `Server returned ${res.status}`)
      }
      setUsers((await res.json()).users || [])
      setError(null)
    } catch (e) {
      setError(e.message || 'Could not reach the backend')
      setUsers(prev => prev || [])
    } finally {
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    if (!active) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load()
  }, [active, load])

  const since = users?.length ? users.reduce((min, u) => (u.since && u.since < min ? u.since : min), users[0].since) : null

  return (
    <div className="w-full max-w-[860px] mx-auto p-4 sm:p-6 lg:p-8">
      <div className="mb-6 flex items-start justify-between gap-3">
        <div>
          <h1 className="text-lg sm:text-xl font-bold text-text-primary tracking-tight flex items-center gap-2.5">
            <span className="w-9 h-9 rounded-[var(--radius-md)] bg-accent/10 border border-accent/20 flex items-center justify-center shrink-0">
              <BarChart3 size={18} className="text-accent" aria-hidden />
            </span>
            Token usage
          </h1>
          <p className="text-[11px] text-text-muted mt-1.5 sm:ml-[46px]">
            Overall LLM tokens consumed per user{since ? ` — counting since ${fmtDate(since)}` : ''}. Cost tracking lives in Azure AI Foundry.
          </p>
        </div>
        <Button variant="secondary" icon={RefreshCw} loading={refreshing}
                onClick={() => { setRefreshing(true); load() }}>
          Refresh
        </Button>
      </div>

      {users === null ? (
        <div className="space-y-3" aria-busy="true">
          <Card className="p-4"><Skeleton className="h-5 w-40 mb-2" /><Skeleton className="h-3 w-64" /></Card>
          <Card className="p-4"><Skeleton className="h-5 w-40 mb-2" /><Skeleton className="h-3 w-64" /></Card>
        </div>
      ) : error && users.length === 0 ? (
        <EmptyState icon={WifiOff} tone="danger" title="Couldn't load token usage" description={error}
                    action={<Button variant="secondary" icon={RefreshCw} onClick={load}>Try again</Button>} />
      ) : users.length === 0 ? (
        <EmptyState icon={BarChart3} title="No usage recorded yet"
                    description="Token tracking starts with the next chat message — totals will appear here per user." />
      ) : (
        <Card className="overflow-hidden">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border-subtle text-[10px] uppercase tracking-wider text-text-muted">
                <th className="text-left font-medium px-4 py-2.5">User</th>
                <th className="text-right font-medium px-4 py-2.5">Total tokens</th>
                <th className="text-right font-medium px-4 py-2.5 hidden sm:table-cell">Prompt / completion</th>
                <th className="text-right font-medium px-4 py-2.5 hidden sm:table-cell">Last active</th>
              </tr>
            </thead>
            <tbody>
              {users.map(u => (
                <tr key={u.upn} className="border-b border-border-subtle last:border-0">
                  <td className="px-4 py-3 text-text-primary font-medium truncate max-w-[220px]">{u.upn}</td>
                  <td className="px-4 py-3 text-right font-semibold text-accent" title={`${u.total_tokens.toLocaleString()} tokens`}>
                    {formatTokens(u.total_tokens)}
                  </td>
                  <td className="px-4 py-3 text-right text-text-muted hidden sm:table-cell">
                    {formatTokens(u.prompt_tokens)} / {formatTokens(u.completion_tokens)}
                  </td>
                  <td className="px-4 py-3 text-right text-text-muted hidden sm:table-cell">{fmtDate(u.last_active)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  )
}
