import { useState, useEffect, useCallback, useMemo } from 'react'
import ReactECharts from 'echarts-for-react'
import {
  TrendingUp, IndianRupee, Server, PiggyBank,
  RefreshCw, AlertCircle, ArrowUpRight, ArrowDownRight, History,
} from 'lucide-react'
import clsx from 'clsx'
import { Button, Card, Skeleton, EmptyState } from './ui'
import { apiFetch } from '../lib/api'

/* ---------------------------------------------------------------- Utils */

function fmt(val) {
  if (val == null || isNaN(val)) return '₹0'
  if (val >= 10000000) return `₹${(val / 10000000).toFixed(1)}Cr`
  if (val >= 100000) return `₹${(val / 100000).toFixed(1)}L`
  if (val >= 1000) return `₹${(val / 1000).toFixed(1)}K`
  return `₹${Math.round(val)}`
}

function fmtDate(str) {
  if (!str) return ''
  const d = new Date(str)
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
}

/* ------------------------------------------------------------- Chart kit
   Categorical slots are CVD-validated for the dark surface (#121214) with
   the dataviz six-check validator — do not reorder or swap them casually.
   Single-series charts use the product accent; identity charts use SLOTS. */
const ACCENT = '#60a5fa'
const CAT_SLOTS = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181']
const OTHER_GRAY = '#52525b'

const GRID_LINE = { lineStyle: { color: '#27272a', width: 1, type: 'solid' } } // solid hairline, never dashed
const AXIS_LABEL = { color: '#71717a', fontSize: 10 }
const TOOLTIP_BASE = {
  backgroundColor: '#1c1c1f',
  borderColor: '#3f3f46',
  textStyle: { color: '#f4f4f5', fontSize: 12 },
  padding: [8, 12],
}
const tooltipHtml = (name, value, extra = '') =>
  `<div style="font-size:11px;color:#71717a">${name}</div>` +
  `<div style="font-size:14px;font-weight:600;color:#f4f4f5;margin-top:2px">${value}${extra}</div>`

/* ---------------------------------------------------------- Stat tile */

function StatTile({ title, value, change, icon: Icon, accent, subtitle }) {
  const up = change > 0
  return (
    <Card className="p-4 flex flex-col justify-between min-h-[116px] hover:border-border transition-colors duration-[var(--duration-fast)]">
      <div className="flex items-center justify-between">
        <div className={clsx('w-9 h-9 rounded-[var(--radius-md)] flex items-center justify-center', accent)}>
          <Icon size={17} aria-hidden />
        </div>
        {change != null && change !== 0 && (
          <span className={clsx(
            'flex items-center gap-0.5 text-[11px] font-semibold px-2 py-0.5 rounded-full',
            up ? 'bg-danger/10 text-danger' : 'bg-success/10 text-success',
          )}>
            {up ? <ArrowUpRight size={11} aria-hidden /> : <ArrowDownRight size={11} aria-hidden />}
            {Math.abs(change).toFixed(1)}%
            <span className="sr-only">{up ? 'increase' : 'decrease'} vs previous week</span>
          </span>
        )}
      </div>
      <div className="mt-3">
        <p className="text-2xl font-semibold text-text-primary tracking-tight leading-none">{value}</p>
        <p className="text-[11px] text-text-muted mt-1.5">{title}</p>
        {subtitle && <p className="text-[10px] text-text-muted/70 mt-0.5">{subtitle}</p>}
      </div>
    </Card>
  )
}

/* ------------------------------------------------------- Chart wrapper */

function ChartPanel({ title, children, className, right }) {
  return (
    <Card className={clsx('p-5', className)}>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-[11px] font-semibold text-text-secondary tracking-wide uppercase">{title}</h3>
        {right}
      </div>
      {children}
    </Card>
  )
}

function NoData({ height = 280 }) {
  return (
    <div style={{ height }} className="flex items-center justify-center text-text-muted text-xs">
      No data for this period
    </div>
  )
}

/* ------------------------------------------- Segmented bar (services)
   Tall segmented bar: one whole split into <= 6 parts. Labels print inside
   blocks only where they fit; a legend carries the names; every part is
   reachable via its accessible name and a native tooltip. */
function SegmentedBar({ items }) {
  const { parts, total } = useMemo(() => {
    const sorted = [...items].sort((a, b) => b.cost - a.cost)
    const top = sorted.slice(0, 5)
    const rest = sorted.slice(5)
    const otherTotal = rest.reduce((s, r) => s + r.cost, 0)
    const list = top.map((item, i) => ({ name: item.environment, value: item.cost, color: CAT_SLOTS[i] }))
    if (otherTotal > 0) list.push({ name: `Other (${rest.length})`, value: otherTotal, color: OTHER_GRAY })
    return { parts: list, total: list.reduce((s, p) => s + p.value, 0) }
  }, [items])

  if (!total) return <NoData height={160} />

  return (
    <div>
      <div
        role="img"
        aria-label={`Cost split by service: ${parts.map(p => `${p.name} ${fmt(p.value)} (${Math.round((p.value / total) * 100)}%)`).join(', ')}`}
        className="flex w-full h-7 rounded-[var(--radius-sm)] overflow-hidden"
        style={{ gap: 2 }}
      >
        {parts.map((p) => {
          const pctNum = (p.value / total) * 100
          const pct = `${Math.round(pctNum)}%`
          return (
            <div
              key={p.name}
              title={`${p.name} — ${fmt(p.value)} (${pct})`}
              style={{ width: `${pctNum}%`, background: p.color, minWidth: 3 }}
              className="h-full rounded-[4px] flex items-center transition-opacity duration-[var(--duration-fast)] hover:opacity-85"
            >
              {pctNum >= 9 && (
                <span className="text-[10px] font-semibold pl-1.5 text-white/95 whitespace-nowrap">{pct}</span>
              )}
            </div>
          )
        })}
      </div>

      {/* Legend: names in block order; the colored swatch carries identity */}
      <ul className="mt-4 space-y-2 list-none">
        {parts.map((p) => (
          <li key={p.name} className="flex items-center gap-2 text-xs">
            <span aria-hidden className="w-2.5 h-2.5 rounded-[3px] shrink-0" style={{ background: p.color }} />
            <span className="text-text-secondary truncate flex-1" title={p.name}>{p.name}</span>
            <span className="text-text-primary font-medium tnum">{fmt(p.value)}</span>
            <span className="text-text-muted tnum w-10 text-right">{Math.round((p.value / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

/* ------------------------------------------------- Savings meter card */

function SavingsMeter({ savings, projection }) {
  const pct = projection > 0 ? Math.min((savings / projection) * 100, 100) : 0
  return (
    <div className="flex flex-col justify-center h-full py-2">
      <p className="text-3xl font-semibold text-text-primary tracking-tight">{fmt(savings)}</p>
      <p className="text-[11px] text-text-muted mt-1">estimated saveable per month</p>

      <div
        role="meter"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
        aria-label={`Savings potential: ${Math.round(pct)} percent of projected monthly spend`}
        className="mt-5 h-2.5 w-full rounded-full bg-success/15"
      >
        <div
          className="h-full rounded-full bg-success transition-[width] duration-[var(--duration-slow)] ease-[var(--ease-out-quart)]"
          style={{ width: `${pct}%` }}
        />
      </div>
      <div className="flex justify-between mt-2 text-[10px] text-text-muted">
        <span className="tnum">{Math.round(pct)}% of projected spend</span>
        <span className="tnum">of {fmt(projection)}</span>
      </div>
    </div>
  )
}

/* ----------------------------------------------------------- Skeleton */

function DashboardSkeleton() {
  return (
    <div className="p-4 sm:p-5 lg:p-6 space-y-5 w-full max-w-[1600px] mx-auto" aria-busy="true" aria-label="Loading dashboard">
      <div className="flex items-center justify-between">
        <div>
          <Skeleton className="h-6 w-44 mb-2" />
          <Skeleton className="h-3 w-56" />
        </div>
        <Skeleton className="h-10 w-24" />
      </div>
      <div className="grid grid-cols-1 min-[480px]:grid-cols-2 xl:grid-cols-4 gap-3 xl:gap-4">
        {[...Array(4)].map((_, i) => (
          <Card key={i} className="p-4 h-[116px]">
            <Skeleton className="w-9 h-9 rounded-[var(--radius-md)] mb-4" />
            <Skeleton className="h-6 w-24 mb-2" />
            <Skeleton className="h-3 w-16" />
          </Card>
        ))}
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card className="xl:col-span-2 p-5 h-[340px]">
          <Skeleton className="h-3.5 w-36 mb-4" />
          <Skeleton className="h-[260px] w-full rounded-[var(--radius-md)]" />
        </Card>
        <Card className="p-5 h-[340px]">
          <Skeleton className="h-3.5 w-28 mb-4" />
          <Skeleton className="h-7 w-full rounded-[var(--radius-sm)] mb-4" />
          {[...Array(5)].map((_, i) => <Skeleton key={i} className="h-3.5 w-full mb-2.5" />)}
        </Card>
      </div>
    </div>
  )
}

/* --------------------------------------------------------------- Main */

export default function Dashboard({ active = true }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [refreshing, setRefreshing] = useState(false)

  // load() performs no synchronous setState — all updates land after the await
  const load = useCallback(async () => {
    try {
      const res = await apiFetch('/api/dashboard')
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `The server returned ${res.status}`)
      }
      setData(await res.json())
      setError(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  const refresh = useCallback(() => { setRefreshing(true); setError(null); load() }, [load])
  const retry = useCallback(() => { setLoading(true); setError(null); load() }, [load])

  // Fetch-on-mount + genuine 2-minute auto-refresh (the header promises it).
  // Polling only runs while the dashboard view is actually visible — the
  // component stays mounted when hidden (view keep-alive) and this project
  // has an Azure 429 history.
  useEffect(() => {
    if (!active) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load()
    const interval = setInterval(load, 120000)
    return () => clearInterval(interval)
  }, [load, active])

  const dailyTrend = data?.daily_trend
  const byResource = data?.by_resource

  /* Trend: single series — 2px line, 10% area wash, solid hairline grid */
  const trendOption = useMemo(() => {
    if (!dailyTrend?.length) return null
    return {
      backgroundColor: 'transparent',
      textStyle: { color: '#a1a1aa', fontFamily: "'Inter', sans-serif" },
      tooltip: {
        trigger: 'axis',
        ...TOOLTIP_BASE,
        axisPointer: { lineStyle: { color: '#3f3f46' } },
        formatter: (params) => tooltipHtml(params[0].name, fmt(params[0].value)),
      },
      grid: { top: 16, right: 12, bottom: 32, left: 54 },
      xAxis: {
        type: 'category',
        data: dailyTrend.map(d => fmtDate(d.date)),
        axisLine: GRID_LINE,
        axisTick: { show: false },
        axisLabel: { ...AXIS_LABEL, interval: 'auto' },
      },
      yAxis: {
        type: 'value',
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: GRID_LINE,
        axisLabel: { ...AXIS_LABEL, formatter: (v) => fmt(v) },
      },
      series: [{
        name: 'Daily cost',
        type: 'line',
        data: dailyTrend.map(d => d.cost),
        smooth: 0.3,
        showSymbol: false,
        symbolSize: 8,
        lineStyle: { width: 2, color: ACCENT, cap: 'round', join: 'round' },
        itemStyle: { color: ACCENT, borderColor: '#121214', borderWidth: 2 },
        areaStyle: { color: ACCENT, opacity: 0.1 },
      }],
      animationDuration: 400,
      animationEasing: 'cubicOut',
    }
  }, [dailyTrend])

  /* Ranked horizontal bars: one hue, <=24px, 4px rounded data-end */
  const barOption = useMemo(() => {
    if (!byResource?.length) return null
    const resources = byResource.slice(0, 10).reverse()
    return {
      backgroundColor: 'transparent',
      textStyle: { color: '#a1a1aa', fontFamily: "'Inter', sans-serif" },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(96,165,250,0.06)' } },
        ...TOOLTIP_BASE,
        formatter: (params) => tooltipHtml(params[0].name, fmt(params[0].value)),
      },
      grid: { top: 4, right: 16, bottom: 26, left: 112 },
      xAxis: {
        type: 'value',
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: GRID_LINE,
        axisLabel: { ...AXIS_LABEL, formatter: (v) => fmt(v) },
      },
      yAxis: {
        type: 'category',
        data: resources.map(r => r.resource),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: '#a1a1aa', fontSize: 10, width: 104, overflow: 'truncate',
        },
      },
      series: [{
        name: 'Cost (7 days)',
        type: 'bar',
        data: resources.map(r => r.cost),
        itemStyle: { color: ACCENT, borderRadius: [0, 4, 4, 0], opacity: 0.85 },
        emphasis: { itemStyle: { opacity: 1 } },
        barWidth: 14,
        barCategoryGap: '40%',
      }],
      animationDuration: 400,
      animationEasing: 'cubicOut',
    }
  }, [byResource])

  if (loading) return <DashboardSkeleton />

  if (error && !data) {
    return (
      <div className="h-full flex items-center justify-center p-6">
        <EmptyState
          icon={AlertCircle}
          tone="danger"
          title="Couldn't load the dashboard"
          description={error}
          action={<Button variant="primary" icon={RefreshCw} onClick={retry}>Try again</Button>}
        />
      </div>
    )
  }

  if (!data) return null

  const { kpis, comparison } = data

  return (
    <div
      className={clsx(
        'p-4 sm:p-5 lg:p-6 space-y-4 lg:space-y-5 w-full max-w-[1600px] mx-auto',
        'transition-opacity duration-[var(--duration-base)]',
        refreshing && 'opacity-60 pointer-events-none',
      )}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-lg sm:text-xl font-bold text-text-primary tracking-tight">Cost dashboard</h1>
          <p className="text-[11px] text-text-muted mt-0.5">Live Azure cost analytics, refreshed every 2 minutes</p>
        </div>
        <Button variant="secondary" size="md" icon={RefreshCw} loading={refreshing} onClick={refresh}>
          Refresh
        </Button>
      </div>

      {/* Mixed-currency / partial-data honesty banners */}
      {kpis?.currency_warning && (
        <div role="status" className="flex items-start gap-2.5 bg-danger/10 border border-danger/25 rounded-[var(--radius-md)] px-4 py-3">
          <AlertCircle size={14} className="text-danger shrink-0 mt-0.5" aria-hidden />
          <p className="text-xs text-danger leading-relaxed">{kpis.currency_warning}</p>
        </div>
      )}
      {kpis?.data_incomplete && (
        <div role="status" className="flex items-start gap-2.5 bg-warning/10 border border-warning/25 rounded-[var(--radius-md)] px-4 py-3">
          <AlertCircle size={14} className="text-warning shrink-0 mt-0.5" aria-hidden />
          <p className="text-xs text-warning leading-relaxed">
            One or more subscriptions failed to respond — totals below may undercount actual spend.
          </p>
        </div>
      )}

      {/* Stale-data banner: the backend serves cached data when Azure fails */}
      {data.stale && (
        <div role="status" className="flex items-start gap-2.5 bg-warning/10 border border-warning/25 rounded-[var(--radius-md)] px-4 py-3">
          <History size={14} className="text-warning shrink-0 mt-0.5" aria-hidden />
          <p className="text-xs text-warning leading-relaxed">
            Showing cached data — the live refresh failed. {data.note}
          </p>
        </div>
      )}

      {/* KPI row of stat tiles */}
      <div className="grid grid-cols-1 min-[480px]:grid-cols-2 xl:grid-cols-4 gap-3 xl:gap-4">
        <StatTile title="Weekly spend" value={fmt(kpis?.weekly_spend)} change={kpis?.change_pct} icon={IndianRupee} accent="bg-accent/15 text-accent" subtitle="Last 7 days" />
        <StatTile title="Monthly projection" value={fmt(kpis?.monthly_projection)} icon={TrendingUp} accent="bg-info/15 text-info" subtitle="At the current run rate" />
        <StatTile title="Resources tracked" value={kpis?.resources_tracked || 0} icon={Server} accent="bg-success/15 text-success" subtitle="With spend this week" />
        <StatTile title="Potential savings" value={fmt(kpis?.potential_savings)} icon={PiggyBank} accent="bg-warning/15 text-warning" subtitle={kpis?.potential_savings_basis || 'Heuristic estimate'} />
      </div>

      {/* Row 1: trend + service split */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <ChartPanel title="Daily cost trend" className="xl:col-span-2">
          {trendOption
            ? <ReactECharts option={trendOption} style={{ height: 280 }} opts={{ renderer: 'canvas' }} />
            : <NoData />}
        </ChartPanel>

        <ChartPanel title="Cost by service · 7 days">
          {data.by_environment?.length
            ? <SegmentedBar items={data.by_environment} />
            : <NoData height={160} />}
        </ChartPanel>
      </div>

      {/* Row 2: ranked bars + meter + week-over-week table */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <ChartPanel title="Top resources by cost" className="xl:col-span-5">
          {barOption
            ? <ReactECharts option={barOption} style={{ height: 320 }} opts={{ renderer: 'canvas' }} />
            : <NoData height={320} />}
        </ChartPanel>

        <ChartPanel title="Savings potential" className="xl:col-span-3">
          <SavingsMeter savings={kpis?.potential_savings || 0} projection={kpis?.monthly_projection || 0} />
        </ChartPanel>

        <ChartPanel title="Week-over-week change" className="xl:col-span-4">
          <div className="h-[320px] overflow-y-auto -mx-1 px-1">
            {comparison?.length > 0 ? (
              <table className="w-full text-xs">
                <caption className="sr-only">Per-resource cost comparison, this week versus last week</caption>
                <thead className="sticky top-0 bg-surface-1 z-10">
                  <tr className="border-b border-border">
                    <th scope="col" className="text-left text-text-muted font-medium py-2 pr-2">Resource</th>
                    <th scope="col" className="text-right text-text-muted font-medium py-2 px-1">This week</th>
                    <th scope="col" className="text-right text-text-muted font-medium py-2 pl-1 w-16">Change</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.slice(0, 15).map((row, i) => {
                    const ch = row.change_pct || 0
                    return (
                      <tr key={i} className="border-b border-border-subtle/40 hover:bg-surface-2/30 transition-colors duration-[var(--duration-fast)]">
                        <td className="py-2 pr-2 text-text-secondary truncate max-w-[110px]" title={row.resource}>{row.resource}</td>
                        <td className="py-2 px-1 text-right text-text-primary font-medium tnum">{fmt(row.this_week || 0)}</td>
                        <td className="py-2 pl-1 text-right">
                          <span className={clsx(
                            'font-semibold text-[11px] tnum',
                            ch > 5 ? 'text-danger' : ch < -5 ? 'text-success' : 'text-text-muted',
                          )}>
                            {ch > 0 ? '+' : ''}{ch.toFixed(0)}%
                          </span>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            ) : (
              <NoData height={300} />
            )}
          </div>
        </ChartPanel>
      </div>
    </div>
  )
}
