import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getApiErrorMessage } from '../api/client'
import {
  exportProcurementCsv,
  fetchFacilities,
  fetchMedicines,
  fetchProcurement,
} from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { Pagination } from '../components/ui/Pagination'
import { StatusBadge } from '../components/ui/StatusBadge'

const PAGE_SIZE = 25

export function ProcurementPage() {
  const [facilities, setFacilities] = useState([])
  const [medicines, setMedicines] = useState([])

  const [search, setSearch] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('')
  const [medicineFilter, setMedicineFilter] = useState('')
  const [overdueOnly, setOverdueOnly] = useState(false)
  const [page, setPage] = useState(1)
  const [reloadTick, setReloadTick] = useState(0)

  const [data, setData] = useState({ items: [], total: 0, pages: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')

  useEffect(() => {
    let active = true
    Promise.all([
      fetchFacilities({ page: 1, page_size: 200 }),
      fetchMedicines({ page: 1, page_size: 200 }),
    ])
      .then(([facRes, medRes]) => {
        if (!active) return
        setFacilities(facRes.items)
        setMedicines(medRes.items)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [])

  const refreshPlan = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  const buildFilterParams = useCallback(() => {
    const params = { overdue_only: overdueOnly }
    if (search.trim()) params.search = search.trim()
    if (facilityFilter) params.facility_id = facilityFilter
    if (medicineFilter) params.medicine_id = medicineFilter
    return params
  }, [search, facilityFilter, medicineFilter, overdueOnly])

  useEffect(() => {
    let active = true
    const params = { ...buildFilterParams(), page, page_size: PAGE_SIZE }

    fetchProcurement(params)
      .then((res) => {
        if (active) {
          setData(res)
          setError('')
        }
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load procurement plan'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [page, buildFilterParams, reloadTick])

  async function handleExportCsv() {
    setExporting(true)
    setExportError('')
    try {
      const blob = await exportProcurementCsv(buildFilterParams())
      const url = window.URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'procurement_plan.csv'
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      window.URL.revokeObjectURL(url)
    } catch (err) {
      setExportError(getApiErrorMessage(err, 'Failed to export CSV'))
    } finally {
      setExporting(false)
    }
  }

  const overdueCount = data.items.filter((i) => i.is_overdue).length
  const totalUnits = data.items.reduce((acc, i) => acc + i.quantity, 0)

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Procurement Plan</h1>
          <p className="mt-1 text-sm text-slate-600">
            Pack-rounded purchase recommendations accounting for usable stock, incoming orders, and approved transfers.
          </p>
        </div>

        <button
          type="button"
          disabled={exporting}
          onClick={handleExportCsv}
          className="inline-flex items-center justify-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 shadow-xs hover:bg-slate-50 disabled:opacity-60"
        >
          {exporting ? 'Exporting...' : 'Export CSV'}
        </button>
      </div>

      {/* Filters */}
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="proc-search" className="block text-xs font-medium text-slate-600">
              Search facility or medicine
            </label>
            <input
              id="proc-search"
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value)
                setPage(1)
              }}
              placeholder="e.g. Amoxicillin..."
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="proc-fac" className="block text-xs font-medium text-slate-600">
              Facility
            </label>
            <select
              id="proc-fac"
              value={facilityFilter}
              onChange={(e) => {
                setFacilityFilter(e.target.value)
                setPage(1)
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            >
              <option value="">All facilities</option>
              {facilities.map((f) => (
                <option key={f._id} value={f._id}>
                  {f.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="proc-med" className="block text-xs font-medium text-slate-600">
              Medicine
            </label>
            <select
              id="proc-med"
              value={medicineFilter}
              onChange={(e) => {
                setMedicineFilter(e.target.value)
                setPage(1)
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            >
              <option value="">All medicines</option>
              {medicines.map((m) => (
                <option key={m._id} value={m._id}>
                  {m.name}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-end pb-1">
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={overdueOnly}
                onChange={(e) => {
                  setOverdueOnly(e.target.checked)
                  setPage(1)
                }}
                className="h-4 w-4 rounded border-slate-300 text-teal-600"
              />
              Overdue (&ldquo;Order now&rdquo;) only
            </label>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap gap-4 border-t border-slate-100 pt-3 text-xs text-slate-600">
          <span>
            Recommendations: <strong className="text-slate-900">{data.total}</strong>
          </span>
          <span>
            Page Order now: <strong className="text-rose-700">{overdueCount}</strong>
          </span>
          <span>
            Page total units: <strong className="text-slate-900">{totalUnits}</strong>
          </span>
        </div>
      </section>

      <ErrorBanner message={exportError} />
      <ErrorBanner message={error} onRetry={refreshPlan} />

      {loading ? (
        <LoadingState message="Loading procurement recommendations..." />
      ) : data.items.length === 0 ? (
        <EmptyState
          title="No purchase orders needed"
          description="Existing stock, incoming orders, and approved transfers cover current demand — or run analysis from the Dashboard."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          {/* Desktop table */}
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Medicine</th>
                  <th className="px-4 py-3">Facility</th>
                  <th className="px-4 py-3 text-right">Order Qty</th>
                  <th className="px-4 py-3 text-right">Lead Time</th>
                  <th className="px-4 py-3">Supply Offset</th>
                  <th className="px-4 py-3">Order By</th>
                  <th className="px-4 py-3 text-right">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((item) => (
                  <tr
                    key={`${item.facility_id}-${item.medicine_id}`}
                    className="hover:bg-slate-50/70"
                  >
                    <td className="px-4 py-3">
                      <Link
                        to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                        className="font-semibold text-slate-900 hover:text-teal-700"
                      >
                        {item.medicine_name || item.medicine_id}
                      </Link>
                      <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                        <span>Pack: {item.pack_size || '—'}</span>
                        {item.cold_chain && <StatusBadge label="Cold Chain" tone="watch" />}
                      </div>
                      {item.explanation && (
                        <p className="mt-1 max-w-sm text-[11px] leading-snug text-slate-500">
                          {item.explanation}
                        </p>
                      )}
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {item.facility_name || item.facility_id}
                    </td>
                    <td className="px-4 py-3 text-right font-bold text-slate-900">
                      {item.quantity} {item.medicine_unit || 'units'}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-600">
                      {item.lead_time_days != null ? `${item.lead_time_days}d` : '—'}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">
                      Usable {item.usable_stock} · In {item.incoming_orders_qty} · Approved{' '}
                      {item.approved_inbound_qty}
                    </td>
                    <td className="px-4 py-3">
                      {item.is_overdue ? (
                        <div>
                          <StatusBadge label="Order now" tone="critical" />
                          <p className="mt-1 text-[11px] text-rose-700">Due {item.order_by}</p>
                        </div>
                      ) : (
                        <StatusBadge label={item.order_by_label} tone="watch" />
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
            {data.items.map((item) => (
              <div key={`${item.facility_id}-${item.medicine_id}`} className="space-y-2.5 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <Link
                      to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                      className="font-semibold text-slate-900 hover:text-teal-700"
                    >
                      {item.medicine_name || item.medicine_id}
                    </Link>
                    <p className="text-xs text-slate-500">
                      {item.facility_name || item.facility_id}
                    </p>
                  </div>
                  <StatusBadge
                    label={item.is_overdue ? 'Order now' : item.order_by_label}
                    tone={item.is_overdue ? 'critical' : 'watch'}
                  />
                </div>

                <div className="flex items-center justify-between text-xs text-slate-600">
                  <span>
                    Order:{' '}
                    <strong className="text-slate-900">
                      {item.quantity} {item.medicine_unit || 'units'}
                    </strong>
                  </span>
                  <span>
                    Approved inbound: <strong>{item.approved_inbound_qty}</strong>
                  </span>
                </div>
                {item.explanation && (
                  <p className="text-xs leading-relaxed text-slate-600">{item.explanation}</p>
                )}
              </div>
            ))}
          </div>

          <Pagination
            page={page}
            pages={data.pages}
            total={data.total}
            pageSize={PAGE_SIZE}
            onPageChange={setPage}
          />
        </div>
      )}
    </div>
  )
}
