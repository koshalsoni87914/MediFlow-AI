import { useCallback, useEffect, useState } from 'react'
import { getApiErrorMessage } from '../api/client'
import { fetchTransfers, performTransferAction } from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { Pagination } from '../components/ui/Pagination'
import { StatusBadge } from '../components/ui/StatusBadge'
import { useAuth } from '../context/authState'

const PAGE_SIZE = 20

const STATUS_TABS = [
  { value: '', label: 'All' },
  { value: 'proposed', label: 'Proposed' },
  { value: 'approved', label: 'Approved' },
  { value: 'dispatched', label: 'Dispatched' },
  { value: 'received', label: 'Received' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'cancelled', label: 'Cancelled' },
]

const TRANSFER_STATUS_META = {
  proposed: { label: 'Proposed', tone: 'watch' },
  approved: { label: 'Approved', tone: 'info' },
  dispatched: { label: 'Dispatched', tone: 'high' },
  received: { label: 'Received', tone: 'ok' },
  rejected: { label: 'Rejected', tone: 'critical' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
}

const ACTION_BUTTON_META = {
  approve: {
    label: 'Approve',
    classes: 'bg-teal-600 text-white hover:bg-teal-700',
  },
  reject: {
    label: 'Reject',
    classes: 'border border-rose-300 bg-white text-rose-700 hover:bg-rose-50',
  },
  cancel: {
    label: 'Cancel Approval',
    classes: 'border border-amber-300 bg-white text-amber-800 hover:bg-amber-50',
  },
  dispatch: {
    label: 'Confirm Dispatch',
    classes: 'bg-indigo-600 text-white hover:bg-indigo-700',
  },
  receive: {
    label: 'Confirm Receipt',
    classes: 'bg-emerald-600 text-white hover:bg-emerald-700',
  },
}

export function TransfersPage() {
  const { user } = useAuth()
  const [statusFilter, setStatusFilter] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [reloadTick, setReloadTick] = useState(0)

  const [data, setData] = useState({ items: [], total: 0, pages: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [busyId, setBusyId] = useState(null)
  const [actionError, setActionError] = useState('')
  const [actionSuccess, setActionSuccess] = useState('')

  const refreshTransfers = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true
    const params = { page, page_size: PAGE_SIZE }
    if (statusFilter) params.status = statusFilter
    if (search.trim()) params.search = search.trim()

    fetchTransfers(params)
      .then((res) => {
        if (active) {
          setData(res)
          setError('')
        }
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load transfers'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [page, statusFilter, search, reloadTick])

  async function handleAction(transferId, action) {
    setBusyId(transferId)
    setActionError('')
    setActionSuccess('')
    try {
      const updated = await performTransferAction(transferId, action)
      setActionSuccess(
        `Transfer for ${updated.medicine_name || updated.medicine_id} marked as ${updated.status}.`,
      )
      refreshTransfers()
    } catch (err) {
      setActionError(getApiErrorMessage(err, `Failed to ${action} transfer`))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Transfers</h1>
        <p className="mt-1 text-sm text-slate-600">
          {user?.role === 'pharmacist'
            ? 'Review linked inter-facility transfers and confirm dispatch or receipt.'
            : 'Review proposed transfers, approve or reject recommendations, and track fulfillment.'}
        </p>
      </div>

      {/* Filters */}
      <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap gap-2">
          {STATUS_TABS.map((tab) => (
            <button
              key={tab.value || 'all'}
              type="button"
              onClick={() => {
                setStatusFilter(tab.value)
                setPage(1)
              }}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                statusFilter === tab.value
                  ? 'bg-teal-600 text-white'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div>
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value)
              setPage(1)
            }}
            placeholder="Search donor, receiver, medicine, or reason..."
            className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none sm:max-w-md"
          />
        </div>
      </section>

      <ErrorBanner message={actionError} />
      <ErrorBanner message={error} onRetry={refreshTransfers} />

      {actionSuccess && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
          {actionSuccess}
        </div>
      )}

      {loading ? (
        <LoadingState message="Loading transfer proposals..." />
      ) : data.items.length === 0 ? (
        <EmptyState
          title="No transfers found"
          description="Run analysis from the Dashboard to generate redistribution proposals, or clear active filters."
        />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            {data.items.map((item) => {
              const statusMeta = TRANSFER_STATUS_META[item.status] || {
                label: item.status,
                tone: 'neutral',
              }
              const isBusy = busyId === item._id

              return (
                <article
                  key={item._id}
                  className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <div className="space-y-4">
                    {/* Card Header */}
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-base font-bold text-slate-900">
                            {item.medicine_name || item.medicine_id}
                          </h2>
                          {item.cold_chain && <StatusBadge label="Cold Chain" tone="watch" />}
                        </div>
                        <p className="mt-1 text-sm font-medium text-slate-700">
                          {item.from_name || item.from_id}{' '}
                          <span className="text-teal-600">→</span> {item.to_name || item.to_id}
                        </p>
                      </div>
                      <StatusBadge label={statusMeta.label} tone={statusMeta.tone} />
                    </div>

                    {item.arrives_after_stockout && (
                      <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-800">
                        Late arrival warning: expected arrival ({item.arrival_date}) is after predicted stockout date.
                      </div>
                    )}

                    {/* Metrics grid */}
                    <div className="grid grid-cols-2 gap-3 rounded-lg bg-slate-50 p-3 text-xs sm:grid-cols-4">
                      <div>
                        <p className="text-slate-500">Quantity</p>
                        <p className="mt-0.5 font-bold text-slate-900">
                          {item.quantity} {item.medicine_unit || 'units'}
                        </p>
                      </div>
                      <div>
                        <p className="text-slate-500">Distance</p>
                        <p className="mt-0.5 font-semibold text-slate-800">
                          {item.distance_km != null ? `${item.distance_km.toFixed(1)} km` : '—'}
                        </p>
                      </div>
                      <div>
                        <p className="text-slate-500">Arrival Date</p>
                        <p className="mt-0.5 font-semibold text-slate-800">
                          {item.arrival_date || '—'}
                        </p>
                      </div>
                      <div>
                        <p className="text-slate-500">Transit</p>
                        <p className="mt-0.5 font-semibold text-slate-800">
                          {item.transit_days != null ? `${item.transit_days}d` : '—'}
                        </p>
                      </div>
                    </div>

                    {/* Batch allocations */}
                    <div>
                      <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                        Allocated Batches
                      </p>
                      <div className="mt-1.5 flex flex-wrap gap-2">
                        {item.batch_lines.map((line, idx) => (
                          <span
                            key={`${line.batch_no}-${idx}`}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700"
                          >
                            <span className="font-mono font-semibold">{line.batch_no}</span>
                            <span>· {line.quantity}</span>
                            {line.expiry_date && (
                              <span className="text-slate-500">(exp {line.expiry_date})</span>
                            )}
                          </span>
                        ))}
                      </div>
                    </div>

                    {/* Plain-language explanation */}
                    <p className="rounded-lg border border-slate-100 bg-slate-50/70 p-3 text-xs leading-relaxed text-slate-700">
                      {item.explanation || item.reason}
                    </p>

                    {/* Audit history */}
                    {item.history && item.history.length > 0 && (
                      <div className="text-[11px] text-slate-500">
                        <span className="font-semibold text-slate-600">History: </span>
                        {item.history
                          .map((h) => `${h.status} (${new Date(h.timestamp).toLocaleDateString()})`)
                          .join(' → ')}
                      </div>
                    )}
                  </div>

                  {/* Role-permitted actions */}
                  {item.allowed_actions && item.allowed_actions.length > 0 && (
                    <div className="mt-4 flex flex-wrap justify-end gap-2 border-t border-slate-100 pt-3">
                      {item.allowed_actions.map((act) => {
                        const meta = ACTION_BUTTON_META[act] || {
                          label: act,
                          classes: 'border border-slate-300 text-slate-700',
                        }
                        return (
                          <button
                            key={act}
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleAction(item._id, act)}
                            className={`rounded-lg px-3.5 py-2 text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-55 ${meta.classes}`}
                          >
                            {isBusy ? 'Processing...' : meta.label}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </article>
              )
            })}
          </div>

          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
            <Pagination
              page={page}
              pages={data.pages}
              total={data.total}
              pageSize={PAGE_SIZE}
              onPageChange={setPage}
            />
          </div>
        </div>
      )}
    </div>
  )
}
