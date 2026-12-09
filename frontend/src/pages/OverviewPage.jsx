import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getApiErrorMessage } from '../api/client'
import { fetchFacilities, fetchHealth, fetchInventory, fetchMedicines } from '../api/services'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { StatusBadge } from '../components/ui/StatusBadge'
import { ROLE_LABELS, useAuth } from '../context/authState'

export function OverviewPage() {
  const { user } = useAuth()
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [summary, setSummary] = useState({
    health: null,
    facilitiesTotal: 0,
    medicinesTotal: 0,
    batchesTotal: 0,
    ownFacilityName: null,
  })

  useEffect(() => {
    let active = true

    async function fetchOverview() {
      try {
        const [healthData, facilitiesData, medicinesData, inventoryData] = await Promise.all([
          fetchHealth(),
          fetchFacilities({ page: 1, page_size: 200 }),
          fetchMedicines({ page: 1, page_size: 1 }),
          fetchInventory({ page: 1, page_size: 1 }),
        ])
        if (!active) return
        const ownFac = user?.facility_id
          ? facilitiesData.items.find((f) => f._id === user.facility_id || f.id === user.facility_id)
          : null

        setSummary({
          health: healthData,
          facilitiesTotal: facilitiesData.total,
          medicinesTotal: medicinesData.total,
          batchesTotal: inventoryData.total,
          ownFacilityName: ownFac?.name || null,
        })
        setError('')
      } catch (err) {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load workspace overview'))
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    fetchOverview()
    return () => {
      active = false
    }
  }, [user, reloadTick])

  function handleRetry() {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }

  if (loading) {
    return <LoadingState message="Loading workspace overview..." />
  }

  const dbStatus = summary.health?.database?.status || 'unknown'

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Welcome, {user?.name}</h1>
          <p className="mt-1 text-sm text-slate-600">
            Role: <span className="font-medium text-slate-800">{ROLE_LABELS[user?.role] || user?.role}</span>
            {summary.ownFacilityName ? ` · Facility: ${summary.ownFacilityName}` : ' · District-wide scope'}
          </p>
        </div>
        <StatusBadge
          label={`Database: ${dbStatus}`}
          tone={dbStatus === 'connected' ? 'ok' : dbStatus === 'not_configured' ? 'watch' : 'critical'}
        />
      </div>

      <ErrorBanner message={error} onRetry={handleRetry} />

      <div className="grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Facilities</p>
          <p className="mt-2 text-3xl font-bold text-slate-900">{summary.facilitiesTotal}</p>
          <p className="mt-1 text-xs text-slate-500">Registered healthcare sites</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Medicines</p>
          <p className="mt-2 text-3xl font-bold text-slate-900">{summary.medicinesTotal}</p>
          <p className="mt-1 text-xs text-slate-500">Essential catalog items</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Visible Batches</p>
          <p className="mt-2 text-3xl font-bold text-slate-900">{summary.batchesTotal}</p>
          <p className="mt-1 text-xs text-slate-500">
            {user?.role === 'pharmacist' ? 'Scoped to your facility' : 'Across all facilities'}
          </p>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Link
          to="/inventory"
          className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-teal-500"
        >
          <h2 className="text-base font-semibold text-slate-900 group-hover:text-teal-700">
            Batch Inventory →
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Search batches, inspect expiry dates, filter facilities, and update stock quantities.
          </p>
        </Link>

        {(user?.role === 'pharmacist' || user?.role === 'admin') && (
          <Link
            to="/data-settings"
            className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-teal-500"
          >
            <h2 className="text-base font-semibold text-slate-900 group-hover:text-teal-700">
              Data & Settings →
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              Upload inventory and consumption CSVs with row-level validation
              {user?.role === 'admin' ? ' and edit analysis thresholds.' : '.'}
            </p>
          </Link>
        )}

        {user?.role === 'admin' && (
          <Link
            to="/admin"
            className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-teal-500"
          >
            <h2 className="text-base font-semibold text-slate-900 group-hover:text-teal-700">
              Admin Management →
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              Create and manage users, healthcare facilities, and essential medicines.
            </p>
          </Link>
        )}
      </div>
    </div>
  )
}
