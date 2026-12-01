import { useState, useEffect, useCallback } from 'react'
import {
  FileText, Download, RefreshCw, Play, AlertTriangle, CheckCircle2, WifiOff,
} from 'lucide-react'
import clsx from 'clsx'
import { Button, Card, Badge, Skeleton, EmptyState, Modal, Select } from './ui'
import { useToast } from '../lib/toast'
import { apiFetch } from '../lib/api'

/** Last 12 completed months as {value: '2026-10', label: 'October 2026'} */
function monthOptions() {
  const out = []
  const now = new Date()
  for (let i = 1; i <= 12; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1)
    out.push({
      value: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`,
      label: d.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' }),
    })
  }
  return out
}

const STATUS_TONES = { completed: 'success', failed: 'danger', running: 'accent', queued: 'neutral' }

function RunCard({ run, onShowSummary, onDownload, downloading }) {
  const failed = run.summary?.failed_charts?.length || 0
  return (
    <Card className="p-4">
      <div className="flex items-center gap-2 flex-wrap mb-1.5">
        <Badge tone={STATUS_TONES[run.status] || 'neutral'}>{run.status}</Badge>
        <span className="text-sm font-semibold text-text-primary">{run.month}</span>
        {failed > 0 && <Badge tone="warning" icon={AlertTriangle}>{failed} chart{failed > 1 ? 's' : ''} failed</Badge>}
      </div>
      <p className="text-[11px] text-text-muted truncate">
        {run.requested_by && run.requested_by !== 'local-cli-user' ? `by ${run.requested_by} · ` : ''}
        {run.created_at ? new Date(run.created_at).toLocaleString() : ''}
        {run.error ? ` — ${run.error}` : ''}
      </p>
      {run.status === 'running' && (
        <div className="mt-2.5">
          <div role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={run.progress || 0}
               className="h-2 w-full rounded-full bg-accent/15">
            <div className="h-full rounded-full bg-accent transition-[width] duration-[var(--duration-slow)]"
                 style={{ width: `${run.progress || 0}%` }} />
          </div>
          <p className="text-[10px] text-text-muted mt-1 truncate">{run.current_step || 'Starting…'}</p>
        </div>
      )}
      <div className="flex items-center gap-2 mt-3">
        {run.status === 'completed' && (
          <Button size="sm" variant="primary" icon={Download}
                  loading={downloading === run.id}
                  onClick={() => onDownload(run)}>
            DOCX
          </Button>
        )}
        {(run.summary || run.error) && (
          <Button size="sm" variant="ghost" onClick={() => onShowSummary(run)}>Run summary</Button>
        )}
      </div>
    </Card>
  )
}

export default function Reports({ active = true }) {
  const options = monthOptions()
  const [month, setMonth] = useState(options[0].value)
  const [envs, setEnvs] = useState({ PROD: true, QA: true })
  const [runs, setRuns] = useState(null) // null = loading
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState(null)
  const [summaryRun, setSummaryRun] = useState(null)
  const [downloading, setDownloading] = useState(null)
  const toast = useToast()

  const load = useCallback(async () => {
    try {
      const res = await apiFetch('/api/reports/runs')
      if (!res.ok) throw new Error(`Server returned ${res.status}`)
      setRuns((await res.json()).runs || [])
      setError(null)
    } catch (e) {
      setError(e.message || 'Could not reach the backend')
      setRuns(prev => prev || [])
    }
  }, [])

  const hasLiveRun = (runs || []).some(r => r.status === 'running' || r.status === 'queued')

  // Poll only while this view is visible AND a run is live (429 hygiene)
  useEffect(() => {
    if (!active) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load()
    if (!hasLiveRun) return
    const interval = setInterval(load, 3000)
    return () => clearInterval(interval)
  }, [active, hasLiveRun, load])

  const startRun = async () => {
    setStarting(true)
    try {
      const environments = Object.entries(envs).filter(([, v]) => v).map(([k]) => k)
      const res = await apiFetch('/api/reports/utilisation', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ month, environments }),
      })
      const body = await res.json().catch(() => ({}))
      if (res.ok) {
        toast('success', 'Report run started', `Generating the ${month} utilisation report — this takes a few minutes.`)
        load()
      } else {
        toast('error', 'Could not start the run', body.detail)
      }
    } catch {
      toast('error', 'Could not reach the backend')
    } finally {
      setStarting(false)
    }
  }

  const download = async (run) => {
    setDownloading(run.id)
    try {
      const res = await apiFetch(`/api/reports/runs/${run.id}/download?file=docx`)
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        toast('error', 'Download failed', body.detail)
        return
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `Utilisation_Report_${run.month}.docx`
      a.click()
      URL.revokeObjectURL(url)
    } catch {
      toast('error', 'Download failed', 'The backend is unreachable.')
    } finally {
      setDownloading(null)
    }
  }

  return (
    <div className="w-full max-w-[860px] mx-auto p-4 sm:p-6 lg:p-8">
      <div className="mb-6">
        <h1 className="text-lg sm:text-xl font-bold text-text-primary tracking-tight flex items-center gap-2.5">
          <span className="w-9 h-9 rounded-[var(--radius-md)] bg-accent/10 border border-accent/20 flex items-center justify-center shrink-0">
            <FileText size={18} className="text-accent" aria-hidden />
          </span>
          Utilisation reports
        </h1>
        <p className="text-[11px] text-text-muted mt-1.5 sm:ml-[46px]">
          Generates the monthly PROD &amp; STAGE Word report (alerts, CPU, memory, disk, network, storage) from live Azure metrics.
        </p>
      </div>

      {/* Run form */}
      <Card className="p-4 mb-5">
        <div className="flex flex-wrap items-end gap-3">
          <Select label="Report month" id="report-month" value={month}
                  onChange={e => setMonth(e.target.value)} className="w-44">
            {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select>
          <div>
            <span className="block text-[10px] uppercase tracking-wider font-medium text-text-muted mb-1.5">Environments</span>
            <div className="flex gap-2">
              {['PROD', 'QA'].map(env => (
                <button key={env}
                        aria-pressed={envs[env]}
                        onClick={() => {
                          const next = { ...envs, [env]: !envs[env] }
                          if (next.PROD || next.QA) setEnvs(next) // at least one stays on
                        }}
                        className={clsx(
                          'px-3 h-9 rounded-[var(--radius-md)] text-xs font-medium border transition-colors duration-[var(--duration-fast)]',
                          envs[env]
                            ? 'bg-accent/10 text-accent border-accent/30'
                            : 'bg-surface-2 text-text-muted border-border-subtle hover:text-text-secondary',
                        )}>
                  {env}
                </button>
              ))}
            </div>
          </div>
          <Button variant="primary" icon={Play} loading={starting} onClick={startRun} disabled={hasLiveRun}>
            {hasLiveRun ? 'Run in progress…' : 'Generate report'}
          </Button>
        </div>
      </Card>

      {/* History */}
      {runs === null ? (
        <div className="space-y-3" aria-busy="true">
          <Card className="p-4"><Skeleton className="h-5 w-40 mb-2" /><Skeleton className="h-3 w-64" /></Card>
          <Card className="p-4"><Skeleton className="h-5 w-40 mb-2" /><Skeleton className="h-3 w-64" /></Card>
        </div>
      ) : error && runs.length === 0 ? (
        <EmptyState icon={WifiOff} tone="danger" title="Couldn't load report runs" description={error}
                    action={<Button variant="secondary" icon={RefreshCw} onClick={load}>Try again</Button>} />
      ) : runs.length === 0 ? (
        <EmptyState icon={FileText} title="No reports yet"
                    description="Run your first utilisation report for last month — it replaces the manual screenshot process end to end." />
      ) : (
        <div className="space-y-3">
          {runs.map(run => (
            <RunCard key={run.id} run={run} downloading={downloading}
                     onShowSummary={setSummaryRun} onDownload={download} />
          ))}
        </div>
      )}

      {/* Run summary modal */}
      <Modal open={summaryRun !== null} onClose={() => setSummaryRun(null)}
             title={`Run summary — ${summaryRun?.month || ''}`} size="lg">
        {summaryRun?.error && (
          <p className="text-sm text-danger mb-3">{summaryRun.error}</p>
        )}
        {summaryRun?.summary?.failed_charts?.length > 0 && (
          <>
            <h3 className="text-xs font-semibold text-text-primary mb-1.5">Failed charts (placeholders inserted)</h3>
            <ul className="text-[11px] text-text-secondary space-y-1 mb-4 list-disc pl-4">
              {summaryRun.summary.failed_charts.map((f, i) => (
                <li key={i}><span className="font-mono">{f.chart}</span> — {f.error}</li>
              ))}
            </ul>
          </>
        )}
        {summaryRun?.summary?.empty_series?.length > 0 && (
          <>
            <h3 className="text-xs font-semibold text-text-primary mb-1.5">Series with no data</h3>
            <p className="text-[11px] text-text-secondary mb-4 break-words">{summaryRun.summary.empty_series.join(', ')}</p>
          </>
        )}
        {summaryRun?.summary?.flagged_defaults?.length > 0 && (
          <>
            <h3 className="text-xs font-semibold text-text-primary mb-1.5">Flagged configuration defaults (review)</h3>
            <ul className="text-[11px] text-text-muted space-y-1 list-disc pl-4">
              {summaryRun.summary.flagged_defaults.map((f, i) => <li key={i}>{f}</li>)}
            </ul>
          </>
        )}
        {!summaryRun?.error && !summaryRun?.summary?.failed_charts?.length && (
          <p className="text-sm text-text-secondary flex items-center gap-2">
            <CheckCircle2 size={15} className="text-success" aria-hidden /> All charts generated successfully.
          </p>
        )}
      </Modal>
    </div>
  )
}
