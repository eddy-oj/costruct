import { useTheme } from './theme/ThemeProvider'
import { useAdminDraft, useAdminViewState, confirmAdminLeave } from './admin/AdminShell'
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { BarSeriesOption, LineSeriesOption } from 'echarts/charts'
import type { GridComponentOption, TooltipComponentOption } from 'echarts/components'
import type { ComposeOption, EChartsType } from 'echarts/core'
import {
  api,
  type AIProviderConfiguration,
  type AIUsageAccountView,
  type AIUsageDashboard,
  type AIUsageDashboardRange,
} from './api'
import './AdminAIUsageDashboard.css'

type TrendChartOption = ComposeOption<
  BarSeriesOption | LineSeriesOption | GridComponentOption | TooltipComponentOption
>

const RANGES: Array<{ key: AIUsageDashboardRange; label: string }> = [
  { key: '24h', label: '24 hours' },
  { key: '7d', label: '7 days' },
  { key: '30d', label: '30 days' },
  { key: '12m', label: '12 months' },
  { key: 'all', label: 'All time' },
]

const PROVIDER_NAMES: Record<string, string> = { openai: 'OpenAI', anthropic: 'Anthropic' }

const money = (value: string | null | undefined) => value == null
  ? '—'
  : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: Number(value) < 1 ? 4 : 2 }).format(Number(value))
const number = (value: number) => new Intl.NumberFormat('en-US', { notation: value >= 1_000_000 ? 'compact' : 'standard', maximumFractionDigits: 1 }).format(value)
const delta = (value: number | null | undefined) => value == null ? 'No baseline' : `${value > 0 ? '+' : ''}${value.toFixed(1)}% vs prior`
const dateLabel = (value: string, bucket: string) => new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC',
  ...(bucket === 'hour' ? { hour: '2-digit', minute: '2-digit' } : bucket === 'year' ? { year: 'numeric' } : bucket === 'month' ? { month: 'short', year: '2-digit' } : { day: '2-digit', month: 'short' }),
}).format(new Date(value))

function TrendChart({ data }: { data: AIUsageDashboard }) {
  const { mode } = useTheme()
  const chartText = mode === "light" ? "#465b6d" : "#bbcbd8"
  const chartBorder = mode === "light" ? "#d4dce4" : "#354b5f"
  const chartSurface = mode === "light" ? "#ffffff" : "#15222f"
  const chartAccent = mode === "light" ? "#007787" : "#68d8e4"
  const chartWarning = mode === "light" ? "#8a4c08" : "#ffd094"
  const chartElementRef = useRef<HTMLDivElement>(null)
  const [chart, setChart] = useState<EChartsType | null>(null)
  const points = useMemo(() => {
    const grouped = new Map<string, { cost: number; tokens: number; reported: number | null }>()
    for (const item of data.series) {
      const current = grouped.get(item.bucket_start) || { cost: 0, tokens: 0, reported: null }
      current.cost += Number(item.metered_cost_usd)
      current.tokens += item.billable_tokens
      grouped.set(item.bucket_start, current)
    }
    for (const item of data.reconciliation.series) {
      const current = grouped.get(item.bucket_start) || { cost: 0, tokens: 0, reported: null }
      current.reported = (current.reported || 0) + Number(item.reported_cost_usd)
      grouped.set(item.bucket_start, current)
    }
    return [...grouped.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([bucket, value]) => ({ bucket, ...value }))
  }, [data])
  const option = useMemo<TrendChartOption>(() => ({
    animationDuration: 320,
    animationDurationUpdate: 220,
    animationEasingUpdate: 'cubicOut',
    grid: { top: 28, right: 72, bottom: 46, left: 64, containLabel: false },
    textStyle: { color: '#91a7b8', fontFamily: 'inherit' },
    tooltip: {
      trigger: 'axis',
      renderMode: 'html',
      confine: true,
      backgroundColor: '#07131f',
      borderColor: '#36576f',
      borderWidth: 1,
      padding: 0,
      extraCssText: 'border-radius:10px;box-shadow:0 14px 40px rgba(0,0,0,.45);',
      axisPointer: {
        type: 'cross',
        lineStyle: { color: '#5e7c91', type: 'dashed' },
        label: { color: '#eaf3fa', backgroundColor: '#173047' },
      },
      formatter: (rawParams) => {
        const params = Array.isArray(rawParams) ? rawParams : [rawParams]
        const point = points[Number(params[0]?.dataIndex ?? 0)]
        if (!point) return ''
        return `<div class="ai-cost-dashboard__tooltip"><strong>${dateLabel(point.bucket, data.range.bucket)} UTC</strong><dl><div><dt>Metered cost</dt><dd>${money(String(point.cost))}</dd></div><div><dt>Provider reported</dt><dd>${point.reported == null ? 'Not covered' : money(String(point.reported))}</dd></div><div><dt>Billable tokens</dt><dd>${point.tokens.toLocaleString()}</dd></div></dl></div>`
      },
    },
    xAxis: {
      type: 'category',
      data: points.map((item) => item.bucket),
      boundaryGap: true,
      axisLine: { lineStyle: { color: chartBorder } },
      axisTick: { show: false },
      axisLabel: {
        color: chartText,
        hideOverlap: true,
        margin: 14,
        formatter: (value: string) => dateLabel(value, data.range.bucket),
      },
    },
    yAxis: [
      {
        type: 'value',
        name: 'Cost (USD)',
        nameTextStyle: { color: chartText, align: 'left' },
        axisLabel: { color: chartText, formatter: (value: number) => `$${value < 1 ? value.toFixed(2) : value.toLocaleString()}` },
        splitLine: { lineStyle: { color: chartBorder } },
      },
      {
        type: 'value',
        name: 'Tokens',
        nameTextStyle: { color: chartText, align: 'right' },
        axisLabel: { color: chartText, formatter: (value: number) => number(value) },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: 'Billable tokens',
        type: 'bar',
        yAxisIndex: 1,
        data: points.map((item) => item.tokens),
        barMaxWidth: 20,
        itemStyle: { color: 'rgba(46,201,224,.22)', borderRadius: [3, 3, 0, 0] },
        emphasis: { itemStyle: { color: 'rgba(46,201,224,.5)' } },
        z: 1,
      },
      {
        name: 'Metered cost',
        type: 'line',
        data: points.map((item) => item.cost),
        showSymbol: false,
        symbol: 'circle',
        symbolSize: 8,
        lineStyle: { color: chartAccent, width: 3 },
        itemStyle: { color: chartAccent, borderColor: chartSurface, borderWidth: 2 },
        emphasis: { focus: 'series', scale: 1.35 },
        z: 3,
      },
      {
        name: 'Provider reported',
        type: 'line',
        data: points.map((item) => item.reported),
        connectNulls: false,
        showSymbol: false,
        symbol: 'circle',
        symbolSize: 8,
        lineStyle: { color: chartWarning, width: 2, type: 'dashed' },
        itemStyle: { color: chartWarning, borderColor: chartSurface, borderWidth: 2 },
        emphasis: { focus: 'series', scale: 1.35 },
        z: 4,
      },
    ],
  }), [data.range.bucket, points, chartText, chartBorder, chartSurface, chartAccent, chartWarning])
  useEffect(() => {
    const element = chartElementRef.current
    if (!element) return
    let disposed = false
    let instance: EChartsType | null = null
    let observer: ResizeObserver | null = null
    const resize = () => instance?.resize()
    // Load the charting library only when a chart is actually shown.
    void import('./adminUsageCharts').then(({ init }) => {
      if (disposed) return
      instance = init(element, undefined, { renderer: 'svg' })
      observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize)
      observer?.observe(element)
      window.addEventListener('resize', resize)
      setChart(instance)
    }).catch(() => {
      // The accessible table below still shows every value if the chart cannot load.
    })
    return () => {
      disposed = true
      observer?.disconnect()
      window.removeEventListener('resize', resize)
      instance?.dispose()
    }
  }, [])
  useEffect(() => {
    if (!chart) return
    if (!points.length) {
      chart.clear()
      return
    }
    chart.setOption(option, { notMerge: true, lazyUpdate: true })
  }, [chart, option, points.length])
  return <section className="ai-cost-dashboard__chart" aria-labelledby="ai-cost-chart-title">
    <header><div><small>Time series</small><h3 id="ai-cost-chart-title">Spend and billable tokens</h3></div><div className="ai-cost-dashboard__legend"><span className="metered">Metered cost</span><span className="reported">Provider reported</span><span className="tokens">Billable tokens</span></div></header>
    <div ref={chartElementRef} className="ai-cost-dashboard__chart-canvas" role="img" aria-label="Interactive AI spend and token trend. Hover or focus a period for exact values." hidden={!points.length} />
    {!points.length ? <p className="ai-cost-dashboard__empty">No consumption was recorded in this period.</p> : <>
      <details><summary>Accessible time-series table</summary><div className="ai-cost-dashboard__table-scroll"><table><thead><tr><th>Period</th><th>Metered cost</th><th>Provider reported</th><th>Billable tokens</th></tr></thead><tbody>{points.map((item) => <tr key={item.bucket}><td>{dateLabel(item.bucket, data.range.bucket)}</td><td>{money(String(item.cost))}</td><td>{item.reported == null ? 'Not covered' : money(String(item.reported))}</td><td>{item.tokens.toLocaleString()}</td></tr>)}</tbody></table></div></details>
    </>}
  </section>
}

function ProviderCostSettings({ provider }: { provider: AIProviderConfiguration }) {
  const draft = useAdminDraft()
  const queryClient = useQueryClient()
  const monitoring = provider.cost_monitoring
  const mutation = useMutation({
    mutationFn: (payload: Parameters<typeof api.putAdminAICostMonitoring>[1]) => api.putAdminAICostMonitoring(provider.provider, payload),
    onSuccess: async () => {
      draft.markClean()
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['admin-ai-providers'] }),
        queryClient.invalidateQueries({ queryKey: ['admin-ai-usage-dashboard'] }),
      ])
    },
  })
  const clearCredential = () => mutation.mutate({
    is_enabled: false,
    scope_id: monitoring?.scope_id || '',
    clear_admin_api_key: true,
  })
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const key = String(form.get('admin_api_key') || '').trim()
    mutation.mutate({
      is_enabled: form.get('is_enabled') === 'on',
      scope_id: String(form.get('scope_id') || '').trim(),
      ...(key ? { admin_api_key: key } : {}),
    })
  }
  return <form {...draft.draftProps} className="ai-cost-dashboard__provider-setting" aria-label={`${provider.provider_name} cost monitoring`} onSubmit={submit}>
    <header><div><strong>{provider.provider_name}</strong><small>{monitoring?.credential_configured ? 'Cost credential configured' : 'Admin API key required'}</small></div><b className={`status-${monitoring?.status || 'unconfigured'}`}>{monitoring?.status || 'unconfigured'}</b></header>
    <label><span>Admin API key</span><input name="admin_api_key" type="password" autoComplete="new-password" placeholder={monitoring?.credential_configured ? 'Leave blank to keep current key' : provider.provider === 'anthropic' ? 'sk-ant-admin…' : 'OpenAI Admin API key'} /></label>
    <label><span>{provider.provider === 'openai' ? 'OpenAI project ID' : 'Anthropic workspace ID'} <small>optional</small></span><input name="scope_id" defaultValue={monitoring?.scope_id || ''} placeholder={provider.provider === 'openai' ? 'proj_…' : 'wrkspc_…'} /></label>
    <label className="ai-cost-dashboard__check"><input name="is_enabled" type="checkbox" defaultChecked={monitoring?.is_enabled} /> Enable provider reconciliation</label>
    <div className="ai-cost-dashboard__provider-actions"><button type="submit" disabled={mutation.isPending}>{mutation.isPending ? 'Saving…' : 'Save cost access'}</button>{monitoring?.credential_configured && <button className="danger" type="button" disabled={mutation.isPending} onClick={clearCredential}>Remove cost key</button>}</div>
    {monitoring?.scope_warning && <p className="warning">Unscoped totals include the whole provider organisation.</p>}
    {monitoring?.error && <p role="alert">{monitoring.error}</p>}
    {mutation.isError && <p role="alert">{mutation.error.message}</p>}
  </form>
}

export function AdminAIUsageDashboard({ onClose, embedded = false }: { onClose: () => void; embedded?: boolean }) {
  const draft = useAdminDraft()
  const queryClient = useQueryClient()
  const dialogRef = useRef<HTMLElement>(null)
  const [range, setRange] = useAdminViewState<AIUsageDashboardRange>('usage-range', '30d')
  const [accountView, setAccountView] = useAdminViewState<AIUsageAccountView>('usage-account', 'platform')
  const [provider, setProvider] = useAdminViewState('usage-provider', '')
  const [model, setModel] = useAdminViewState('usage-model', '')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const dashboard = useQuery({
    queryKey: ['admin-ai-usage-dashboard', range, accountView, provider, model],
    queryFn: () => api.adminAIUsageDashboard({ range, accountView, provider, model }),
    placeholderData: keepPreviousData,
    refetchInterval: 30_000,
  })
  const providers = useQuery({ queryKey: ['admin-ai-providers'], queryFn: api.adminAIProviders, refetchInterval: 30_000 })
  const config = useQuery({ queryKey: ['admin-ai-configuration'], queryFn: api.adminAIConfiguration })
  const saveSettings = useMutation({
    mutationFn: (payload: Parameters<typeof api.patchAdminAIConfiguration>[0]) => api.patchAdminAIConfiguration(payload),
    onSuccess: async () => {
      draft.markClean()
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['admin-ai-configuration'] }),
        queryClient.invalidateQueries({ queryKey: ['admin-ai-usage-dashboard'] }),
      ])
    },
  })
  const refresh = useMutation({
    mutationFn: api.refreshAdminAICostMonitoring,
    onSuccess: async () => { await queryClient.invalidateQueries({ queryKey: ['admin-ai-providers'] }) },
  })
  useEffect(() => {
    if (embedded) return
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialogRef.current?.focus()
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), input:not(:disabled), summary, [tabindex]:not([tabindex="-1"])')]
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', keydown)
    return () => {
      window.removeEventListener('keydown', keydown)
      document.body.style.overflow = previousOverflow
      previouslyFocused?.focus()
    }
  }, [onClose, embedded])
  const saveBudget = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const budget = String(form.get('monthly_budget') || '').trim()
    saveSettings.mutate({
      monthly_ai_budget_usd: budget || null,
      ai_cost_variance_tolerance_usd: String(form.get('tolerance_usd') || '0.01'),
      ai_cost_variance_tolerance_percent: String(form.get('tolerance_percent') || '1'),
    })
  }
  const data = dashboard.data
  return <div className={embedded ? "ai-cost-dashboard-inline" : "ai-cost-dashboard-backdrop"} onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={dialogRef} tabIndex={-1} className="ai-cost-dashboard" role={embedded ? "region" : "dialog"} aria-modal={embedded ? undefined : true} aria-labelledby="ai-cost-dashboard-title" aria-busy={dashboard.isFetching}>
      <header className="ai-cost-dashboard__header"><div><small>Platform AI control</small><h2 id="ai-cost-dashboard-title">Usage, cost and drift</h2><p>Metered usage updates immediately. Provider reports reconcile completed UTC days.</p></div><div className="ai-cost-dashboard__header-actions"><button type="button" onClick={() => refresh.mutate()} disabled={refresh.isPending}>{refresh.isPending ? 'Queueing…' : 'Refresh provider data'}</button>{!embedded && <button type="button" aria-label="Close AI usage dashboard" onClick={onClose}>×</button>}</div></header>
      <div className="ai-cost-dashboard__toolbar">
        <div className="ai-cost-dashboard__ranges" aria-label="Dashboard range">{RANGES.map((item) => <button key={item.key} type="button" aria-pressed={range === item.key} onClick={() => setRange(item.key)}>{item.label}</button>)}</div>
        <label>Account<select value={accountView} onChange={(event) => { setAccountView(event.target.value as AIUsageAccountView); setProvider(''); setModel('') }}><option value="platform">Platform spend</option><option value="organization">Organisation BYOK</option></select></label>
        <label>Provider<select value={provider} onChange={(event) => { setProvider(event.target.value); setModel('') }}><option value="">All providers</option>{data?.available_filters.providers.map((item) => <option key={item} value={item}>{PROVIDER_NAMES[item] || item}</option>)}</select></label>
        <label>Model<select value={model} onChange={(event) => setModel(event.target.value)}><option value="">All models</option>{data?.available_filters.models.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
        <button className="ai-cost-dashboard__settings-toggle" type="button" aria-expanded={settingsOpen} onClick={() => setSettingsOpen((value) => !value)}>Monitoring settings</button>
        {dashboard.isFetching && data && <span aria-label="Updating dashboard data…" className="ai-cost-dashboard__refreshing" role="status"><span className="sr-only">Updating dashboard data…</span></span>}
      </div>
      {refresh.data && <p className="ai-cost-dashboard__notice" role="status">Provider refresh: {refresh.data.providers.length ? refresh.data.providers.map((item) => `${PROVIDER_NAMES[item.provider] || item.provider} ${item.status.replace('_', ' ')}`).join(' · ') : 'no enabled providers'}</p>}
      {refresh.isError && <p className="ai-cost-dashboard__error" role="alert">Provider data refresh could not be queued. {refresh.error.message}</p>}
      {dashboard.isLoading && !data && <div className="ai-cost-dashboard__loading"><span /> Loading usage ledger…</div>}
      {dashboard.isError && <p className="ai-cost-dashboard__error" role="alert">Usage and cost data could not be loaded. {dashboard.error.message}</p>}
      {data && <div className="ai-cost-dashboard__body">
        <section className="ai-cost-dashboard__cards" aria-label="AI usage summary">
          <article><small>Metered spend</small><strong>{accountView === 'platform' ? money(data.summary.metered_cost_usd) : 'Usage only'}</strong><span>{delta(data.comparison?.metered_cost_percent)}</span></article>
          <article><small>Provider reported</small><strong>{money(data.reconciliation.provider_reported_cost_usd)}</strong><span>{data.reconciliation.applicable ? 'Completed covered days' : data.reconciliation.reason}</span></article>
          <article className={data.reconciliation.drift ? 'is-danger' : ''}><small>Reconciliation variance</small><strong>{money(data.reconciliation.variance_usd)}</strong><span>{data.reconciliation.drift ? `Outside ${money(data.reconciliation.threshold_usd)} tolerance` : 'Within configured tolerance'}</span></article>
          <article className={`budget-${data.budget.status}`}><small>Monthly budget</small><strong>{data.budget.monthly_budget_usd ? `${money(data.budget.month_to_date_usd)} / ${money(data.budget.monthly_budget_usd)}` : 'Not configured'}</strong><span>{data.budget.percent_used == null ? `Projected ${money(data.budget.projected_month_end_usd)}` : `${data.budget.percent_used.toFixed(1)}% used · projected ${money(data.budget.projected_month_end_usd)}`}</span></article>
          <article><small>Provider calls</small><strong>{number(data.summary.calls)}</strong><span>{delta(data.comparison?.calls_percent)}</span></article>
          <article><small>Billable tokens</small><strong>{number(data.summary.billable_tokens)}</strong><span>{number(data.summary.cached_input_tokens)} cached · {delta(data.comparison?.billable_tokens_percent)}</span></article>
        </section>
        <TrendChart data={data} />
        <div className="ai-cost-dashboard__tables">
          <section><header><div><small>Metered attribution</small><h3>Providers and models</h3></div><span>{data.breakdowns.models.length} models</span></header><div className="ai-cost-dashboard__table-scroll"><table><thead><tr><th>Provider / model</th><th>Calls</th><th>Billable tokens</th><th>Metered cost</th></tr></thead><tbody>{data.breakdowns.models.map((item) => <tr key={`${item.provider}:${item.model}`}><td><strong>{PROVIDER_NAMES[item.provider] || item.provider}</strong><small>{item.model} · metered</small></td><td>{item.calls.toLocaleString()}</td><td>{item.billable_tokens.toLocaleString()}</td><td>{accountView === 'platform' ? money(item.metered_cost_usd) : '—'}</td></tr>)}</tbody></table></div>{!data.breakdowns.models.length && <p className="ai-cost-dashboard__empty">No model usage in this period.</p>}</section>
          <section><header><div><small>Cost drivers</small><h3>Leading organisations</h3></div><span>Top 20</span></header><div className="ai-cost-dashboard__table-scroll"><table><thead><tr><th>Organisation</th><th>Calls</th><th>Billable tokens</th><th>Metered cost</th></tr></thead><tbody>{data.breakdowns.organizations.map((item) => <tr key={item.id}><td><strong>{item.name}</strong></td><td>{item.calls.toLocaleString()}</td><td>{item.billable_tokens.toLocaleString()}</td><td>{accountView === 'platform' ? money(item.metered_cost_usd) : '—'}</td></tr>)}</tbody></table></div>{!data.breakdowns.organizations.length && <p className="ai-cost-dashboard__empty">No organisation usage in this period.</p>}</section>
        </div>
        <section className="ai-cost-dashboard__reconciliation"><header><div><small>External cost evidence</small><h3>Provider reconciliation</h3></div><span className={data.reconciliation.drift ? 'is-danger' : ''}>{data.reconciliation.drift ? 'Drift detected' : data.reconciliation.applicable ? 'Within tolerance' : 'Unavailable'}</span></header>{data.reconciliation.providers.map((item) => <article key={item.provider}><div><strong>{PROVIDER_NAMES[item.provider] || item.provider}</strong><small>{item.covered_from ? `${item.covered_from.slice(0, 10)} to ${item.covered_through || 'pending'} UTC` : 'Awaiting first completed-day report'}</small></div><span><small>Provider</small><b>{money(item.provider_reported_cost_usd)}</b></span><span><small>Metered</small><b>{money(item.metered_covered_cost_usd)}</b></span><span><small>Variance</small><b className={item.drift ? 'is-danger' : ''}>{money(item.variance_usd)}</b></span><span><small>Last sync</small><b>{item.last_synced_at ? new Date(item.last_synced_at).toLocaleString() : item.status}</b></span>{item.scope_warning && <p>Whole-account scope: unrelated provider usage can appear as variance.</p>}</article>)}{!data.reconciliation.applicable && <p>{data.reconciliation.reason}</p>}</section>
      </div>}
      {settingsOpen && <aside className="ai-cost-dashboard__settings" aria-label="AI cost monitoring settings"><header><div><small>Configuration</small><h3>Budget and provider reports</h3></div><button type="button" aria-label="Close monitoring settings" onClick={() => { if (confirmAdminLeave()) { draft.markClean(); setSettingsOpen(false) } }}>×</button></header><form {...draft.draftProps} className="ai-cost-dashboard__budget-form" onSubmit={saveBudget}><label>Monthly budget (USD)<input name="monthly_budget" type="number" min="0.01" step="0.01" defaultValue={config.data?.configuration.monthly_ai_budget_usd || ''} placeholder="No advisory budget" /></label><label>Variance tolerance (USD)<input name="tolerance_usd" type="number" min="0" step="0.01" defaultValue={config.data?.configuration.ai_cost_variance_tolerance_usd || '0.01'} /></label><label>Variance tolerance (%)<input name="tolerance_percent" type="number" min="0" max="100" step="0.1" defaultValue={config.data?.configuration.ai_cost_variance_tolerance_percent || '1'} /></label><button type="submit" disabled={saveSettings.isPending}>{saveSettings.isPending ? 'Saving…' : 'Save thresholds'}</button>{saveSettings.isError && <p role="alert">{saveSettings.error.message}</p>}</form><div className="ai-cost-dashboard__provider-settings">{(providers.data || []).map((item) => <ProviderCostSettings key={item.provider} provider={item} />)}</div><p className="ai-cost-dashboard__settings-note">Admin keys are encrypted and write-only. Provider sync covers completed UTC days and never blocks AI execution.</p></aside>}
    </section>
  </div>
}
