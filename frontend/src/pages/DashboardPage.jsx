import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getApiErrorMessage } from '../api/client'
import { fetchDashboard, runAnalysis } from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { StatusBadge } from '../components/ui/StatusBadge'
import { formatRiskLabel, getRiskTone } from '../components/ui/riskHelpers'
import { ROLE_LABELS, useAuth } from '../context/authState'

function formatTimestamp(isoString) {
  if (!isoString) return 'Not run yet'
  const d = new Date(isoString)
  if (Number.isNaN(d.getTime())) return isoString
  return d.toLocaleString()
}

export function DashboardPage() {
  const { user } = useAuth()
  const canRunAnalysis = user?.role === 'district_officer' || user?.role === 'admin'

  const [dashboard, setDashboard] = useState(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [running, setRunning] = useState(false)
  const [runResult, setRunResult] = useState(null)
  const [runError, setRunError] = useState('')

  const refreshDashboard = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true

    fetchDashboard()
      .then((data) => {
        if (active) {
          setDashboard(data)
          setError('')
        }
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load dashboard data'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [reloadTick])

  async function handleRunAnalysis() {
    setRunning(true)
    setRunError('')
    setRunResult(null)
    try {
      const summary = await runAnalysis()
      setRunResult(summary)
      refreshDashboard()
    } catch (err) {
      setRunError(getApiErrorMessage(err, 'Failed to run analysis'))
    } finally {
      setRunning(false)
    }
  }

  if (loading && !dashboard) {
    return <LoadingState message="Loading supply dashboard..." />
  }

  return (
    <div className="space-y-6">
      {/* Header + Run Analysis action */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Supply Dashboard</h1>
          <p className="mt-1 text-sm text-slate-600">
            {ROLE_LABELS[user?.role] || user?.role} · Last analysis:{' '}
            <span className="font-medium text-slate-800">
              {formatTimestamp(dashboard?.last_run_at)}
            </span>
            {dashboard?.reference_today ? ` · Today: ${dashboard.reference_today}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {canRunAnalysis && (
            <button
              type="button"
              disabled={running}
              onClick={handleRunAnalysis}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-teal-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-65"
            >
              {running && (
                <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />
              )}
              {running ? 'Running Analysis...' : 'Run Analysis'}
            </button>
          )}
        </div>
      </div>

      {/* Analysis progress & completion feedback */}
      {running && (
        <div
          role="status"
          className="rounded-xl border border-teal-200 bg-teal-50 p-4 text-sm text-teal-900"
        >
          <div className="flex items-center justify-between gap-2 font-medium">
            <span>Running 60-day demand forecast and FEFO stockout/expiry simulation...</span>
            <span className="text-xs text-teal-700">In progress</span>
          </div>
          <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-teal-200">
            <div className="h-full w-2/3 animate-pulse rounded-full bg-teal-600" />
          </div>
        </div>
      )}

      {runResult && !running && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
          Analysis <code className="font-mono text-xs">{runResult.run_id}</code> completed in{' '}
          <strong>{runResult.duration_ms} ms</strong> · Evaluated{' '}
          <strong>{runResult.pairs_analyzed}</strong> pairs (
          {runResult.model_counts?.xgboost || 0} XGBoost,{' '}
          {runResult.model_counts?.moving_average_28d || 0} Baseline) ·{' '}
          <strong>{runResult.transfers_proposed || 0}</strong> proposals generated.
        </div>
      )}

      <ErrorBanner message={runError} />
      <ErrorBanner message={error} onRetry={refreshDashboard} />

      {dashboard && (
        <>
          {/* KPI Summary Cards */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-rose-200 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Critical Shortages
                </p>
                <StatusBadge label="Critical" tone="critical" />
              </div>
              <p className="mt-2 text-3xl font-bold text-rose-700">
                {dashboard.critical_shortages}
              </p>
              <p className="mt-1 text-xs text-slate-500">Stockout predicted within 7 days</p>
            </div>

            <div className="rounded-xl border border-amber-200 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Units at Expiry Risk
                </p>
                <StatusBadge label="Expiry Risk" tone="high" />
              </div>
              <p className="mt-2 text-3xl font-bold text-amber-700">
                {dashboard.units_at_expiry_risk}
              </p>
              <p className="mt-1 text-xs text-slate-500">Unused units before batch expiry</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Pending Approvals
                </p>
                <StatusBadge label="Transfers" tone="info" />
              </div>
              <p className="mt-2 text-3xl font-bold text-slate-900">
                {dashboard.pending_approvals}
              </p>
              <p className="mt-1 text-xs text-slate-500">Proposed transfers awaiting decision</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  High &amp; Watch
                </p>
                <StatusBadge label="Monitoring" tone="watch" />
              </div>
              <p className="mt-2 text-3xl font-bold text-slate-900">
                {dashboard.high_risks + dashboard.watch_risks}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {dashboard.high_risks} High · {dashboard.watch_risks} Watch
              </p>
            </div>
          </div>

          {/* Ranked Action List */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-lg font-bold text-slate-900">Ranked Action List</h2>
                <p className="text-xs text-slate-500">
                  Ordered by risk severity, earliest stockout date, and units at expiry risk.
                </p>
              </div>
              <span className="text-xs font-medium text-slate-500">
                {dashboard.ranked_actions.length} actionable item(s)
              </span>
            </div>

            {dashboard.total_pairs_monitored === 0 ? (
              <EmptyState
                title="No analysis results yet"
                description={
                  canRunAnalysis
                    ? 'Click Run Analysis above to forecast demand and calculate stockout and expiry risks.'
                    : 'Ask your District Supply Officer or Admin to run analysis.'
                }
                action={
                  canRunAnalysis && (
                    <button
                      type="button"
                      disabled={running}
                      onClick={handleRunAnalysis}
                      className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700"
                    >
                      Run Analysis
                    </button>
                  )
                }
              />
            ) : dashboard.ranked_actions.length === 0 ? (
              <EmptyState
                title="All monitored medicines are OK"
                description="No shortages or expiry risks were detected across the 60-day forecast horizon."
              />
            ) : (
              <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
                {/* Desktop table */}
                <div className="hidden overflow-x-auto md:block">
                  <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                    <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <tr>
                        <th className="px-4 py-3">#</th>
                        <th className="px-4 py-3">Medicine</th>
                        <th className="px-4 py-3">Facility</th>
                        <th className="px-4 py-3">Risk Level</th>
                        <th className="px-4 py-3 text-right">Cover</th>
                        <th className="px-4 py-3">Stockout Date</th>
                        <th className="px-4 py-3 text-right">Expiry Risk</th>
                        <th className="px-4 py-3">Action</th>
                        <th className="px-4 py-3 text-right">Detail</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {dashboard.ranked_actions.map((item) => (
                        <tr
                          key={`${item.facility_id}-${item.medicine_id}`}
                          className="hover:bg-slate-50/70"
                        >
                          <td className="px-4 py-3 font-mono text-xs text-slate-500">
                            {item.rank}
                          </td>
                          <td className="px-4 py-3">
                            <Link
                              to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                              className="font-semibold text-slate-900 hover:text-teal-700"
                            >
                              {item.medicine_name}
                            </Link>
                            <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                              <span>{item.usable_stock} {item.medicine_unit}</span>
                              {item.cold_chain && <StatusBadge label="Cold Chain" tone="watch" />}
                            </div>
                          </td>
                          <td className="px-4 py-3 text-slate-700">{item.facility_name}</td>
                          <td className="px-4 py-3">
                            <StatusBadge
                              label={formatRiskLabel(item.level)}
                              tone={getRiskTone(item.level)}
                            />
                          </td>
                          <td className="px-4 py-3 text-right font-semibold text-slate-900">
                            {item.days_of_cover != null ? `${item.days_of_cover.toFixed(1)}d` : '—'}
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-700">
                            {item.stockout_date || 'Beyond 60d'}
                          </td>
                          <td className="px-4 py-3 text-right">
                            {item.expiry_units > 0 ? (
                              <span className="font-semibold text-amber-700">
                                {item.expiry_units} {item.medicine_unit}
                              </span>
                            ) : (
                              <span className="text-slate-400">0</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-600">
                            <p className="font-medium text-slate-800">{item.action_type}</p>
                            {item.explanation && (
                              <p className="mt-0.5 max-w-xs text-[11px] leading-snug text-slate-500">
                                {item.explanation}
                              </p>
                            )}
                          </td>
                          <td className="px-4 py-3 text-right">
                            <Link
                              to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                              className="inline-flex items-center rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              Inspect
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Mobile cards */}
                <div className="divide-y divide-slate-200 md:hidden">
                  {dashboard.ranked_actions.map((item) => (
                    <div
                      key={`${item.facility_id}-${item.medicine_id}`}
                      className="space-y-2.5 p-4"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <span className="text-xs font-mono text-slate-400">#{item.rank} · </span>
                          <Link
                            to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                            className="font-semibold text-slate-900 hover:text-teal-700"
                          >
                            {item.medicine_name}
                          </Link>
                          <p className="text-xs text-slate-500">{item.facility_name}</p>
                        </div>
                        <StatusBadge
                          label={formatRiskLabel(item.level)}
                          tone={getRiskTone(item.level)}
                        />
                      </div>

                      <p className="text-xs text-slate-600">{item.explanation || item.summary}</p>

                      <div className="flex items-center justify-between text-xs text-slate-500">
                        <span>Stockout: {item.stockout_date || 'Beyond 60d'}</span>
                        <Link
                          to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                          className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold text-slate-700"
                        >
                          Inspect
                        </Link>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
