import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { getApiErrorMessage } from '../api/client'
import { fetchForecastDetail } from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { StatusBadge } from '../components/ui/StatusBadge'
import { formatRiskLabel, getRiskTone } from '../components/ui/riskHelpers'

export function MedicineDetailPage() {
  const { facilityId, medicineId } = useParams()
  const [detail, setDetail] = useState(null)
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const refreshDetail = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true
    fetchForecastDetail(facilityId, medicineId)
      .then((data) => {
        if (active) {
          setDetail(data)
          setError('')
        }
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load medicine forecast detail'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [facilityId, medicineId, reloadTick])

  const chartData = useMemo(() => {
    if (!detail) return []
    const points = []
    for (const h of detail.history) {
      points.push({
        date: h.date,
        actual: h.stocked_out ? null : h.quantity,
        stockedOut: h.stocked_out ? 0 : null,
        forecast: null,
      })
    }
    for (const f of detail.forecast_points) {
      points.push({
        date: f.date,
        actual: null,
        stockedOut: null,
        forecast: Number(f.demand.toFixed(2)),
      })
    }
    return points
  }, [detail])

  if (loading) {
    return <LoadingState message="Loading medicine forecast and risk details..." />
  }

  if (error) {
    return (
      <div className="space-y-4">
        <Link to="/" className="text-sm font-medium text-teal-700 hover:underline">
          ← Back to Dashboard
        </Link>
        <ErrorBanner message={error} onRetry={refreshDetail} />
      </div>
    )
  }

  if (!detail) {
    return <EmptyState title="Medicine detail unavailable" />
  }

  const riskLevel = detail.risk?.level
  const stockoutDate = detail.risk?.stockout_date
  const expiryUnits = detail.risk?.expiry_units ?? 0
  const daysOfCover = detail.risk?.days_of_cover

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <Link to="/" className="font-medium text-teal-700 hover:underline">
          Dashboard
        </Link>
        <span>/</span>
        <Link to="/inventory" className="font-medium text-teal-700 hover:underline">
          Inventory
        </Link>
        <span>/</span>
        <span className="text-slate-700">{detail.medicine_name}</span>
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-bold text-slate-900">{detail.medicine_name}</h1>
            {detail.cold_chain && <StatusBadge label="Cold Chain" tone="watch" />}
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {detail.facility_name} · Lead time: <strong>{detail.lead_time_days} days</strong> ·
            App today: <strong>{detail.reference_today}</strong>
          </p>
        </div>

        <StatusBadge
          label={`Risk: ${formatRiskLabel(riskLevel)}`}
          tone={getRiskTone(riskLevel)}
        />
      </div>

      {/* KPI cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Predicted Stockout
          </p>
          <p className="mt-2 text-xl font-bold text-slate-900">
            {stockoutDate || 'None in 60d'}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Days of cover:{' '}
            <strong>{daysOfCover != null ? `${daysOfCover.toFixed(1)} days` : '—'}</strong>
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Expiry Risk Units
          </p>
          <p
            className={`mt-2 text-2xl font-bold ${
              expiryUnits > 0 ? 'text-amber-700' : 'text-slate-900'
            }`}
          >
            {expiryUnits} {detail.medicine_unit}
          </p>
          <p className="mt-1 text-xs text-slate-500">Unused on batch expiry date</p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Usable Stock
          </p>
          <p className="mt-2 text-2xl font-bold text-teal-700">
            {detail.usable_stock} {detail.medicine_unit}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Across {detail.batches.length} active/recorded batch(es)
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Forecast Model
            </p>
            <StatusBadge
              label={detail.forecast.model === 'xgboost' ? 'XGBoost' : 'Baseline MA'}
              tone={detail.forecast.model === 'xgboost' ? 'info' : 'neutral'}
            />
          </div>
          <p className="mt-2 text-sm font-bold text-slate-900">
            {detail.forecast.model}
          </p>
          <div className="mt-1.5 space-y-0.5 text-xs text-slate-600">
            <p>
              28d MA WAPE:{' '}
              <strong>
                {((detail.forecast.baseline_error ?? detail.forecast.error) * 100).toFixed(2)}%
              </strong>
            </p>
            <p>
              XGBoost WAPE:{' '}
              <strong>
                {detail.forecast.xgboost_error != null
                  ? `${(detail.forecast.xgboost_error * 100).toFixed(2)}%`
                  : 'N/A (history too short)'}
              </strong>
            </p>
          </div>
        </div>
      </div>

      {/* Plain-language risk explanation */}
      {detail.risk?.explanation && (
        <section className="rounded-xl border border-teal-200 bg-teal-50/70 p-4 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-teal-800">
            Plain-Language Risk Explanation
          </p>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-800">
            {detail.risk.explanation}
          </p>
        </section>
      )}

      {/* History & Forecast Recharts chart */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Consumption History &amp; 60-Day Forecast
            </h2>
            <p className="text-xs text-slate-500">
              Daily {detail.medicine_unit} dispensed (excluding stocked-out days) and projected demand.
            </p>
          </div>
          {stockoutDate && (
            <StatusBadge label={`Stockout: ${stockoutDate}`} tone={getRiskTone(riskLevel)} />
          )}
        </div>

        {chartData.length === 0 ? (
          <EmptyState title="No consumption or forecast points available" />
        ) : (
          <div className="h-80 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 10, right: 20, left: 0, bottom: 10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis
                  dataKey="date"
                  tick={{ fontSize: 11, fill: '#64748b' }}
                  minTickGap={28}
                />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} />
                <Tooltip
                  contentStyle={{
                    borderRadius: '0.75rem',
                    borderColor: '#e2e8f0',
                    fontSize: '12px',
                  }}
                />
                <Legend wrapperStyle={{ fontSize: '12px' }} />
                <ReferenceLine
                  x={detail.reference_today}
                  stroke="#0f172a"
                  strokeDasharray="4 4"
                  label={{ value: 'Today', position: 'top', fill: '#0f172a', fontSize: 11 }}
                />
                {stockoutDate && (
                  <ReferenceLine
                    x={stockoutDate}
                    stroke="#e11d48"
                    strokeDasharray="4 4"
                    label={{ value: 'Stockout', position: 'top', fill: '#e11d48', fontSize: 11 }}
                  />
                )}
                <Line
                  type="monotone"
                  dataKey="actual"
                  name="Historical Demand"
                  stroke="#334155"
                  strokeWidth={2}
                  dot={false}
                  connectNulls={false}
                />
                <Line
                  type="monotone"
                  dataKey="forecast"
                  name="60-Day Forecast"
                  stroke="#0d9488"
                  strokeWidth={2.5}
                  strokeDasharray="6 3"
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </section>

      {/* Batches at this facility */}
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-base font-semibold text-slate-900">Batches (FEFO Order)</h2>
        </div>
        {detail.batches.length === 0 ? (
          <div className="p-5">
            <EmptyState title="No batches recorded for this facility and medicine" />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Batch No</th>
                  <th className="px-4 py-3 text-right">Quantity</th>
                  <th className="px-4 py-3 text-right">Reserved</th>
                  <th className="px-4 py-3 text-right">Available</th>
                  <th className="px-4 py-3">Expiry Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {detail.batches.map((b) => (
                  <tr key={b._id}>
                    <td className="px-4 py-3 font-mono text-xs text-slate-800">{b.batch_no}</td>
                    <td className="px-4 py-3 text-right font-semibold text-slate-900">
                      {b.quantity}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-600">{b.reserved}</td>
                    <td className="px-4 py-3 text-right font-semibold text-teal-700">
                      {Math.max(0, b.quantity - b.reserved)}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-700">{b.expiry_date}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
