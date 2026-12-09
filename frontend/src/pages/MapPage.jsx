import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  APILoadingStatus,
  APIProvider,
  InfoWindow,
  Map,
  Marker,
  Polyline,
  useApiLoadingStatus,
} from '@vis.gl/react-google-maps'
import { getApiErrorMessage } from '../api/client'
import { fetchFacilities, fetchRisks, fetchTransfers } from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { StatusBadge } from '../components/ui/StatusBadge'
import { formatRiskLabel, getRiskTone } from '../components/ui/riskHelpers'

const MAPS_API_KEY = (import.meta.env.VITE_GOOGLE_MAPS_API_KEY || '').trim()

const RISK_PRIORITY = {
  Critical: 0,
  High: 1,
  Watch: 2,
  OK: 3,
}

const RISK_HEX_COLORS = {
  Critical: '#e11d48',
  High: '#d97706',
  Watch: '#0284c7',
  OK: '#059669',
}

function highestRisk(levels) {
  let best = null
  let bestRank = 99
  for (const lvl of levels) {
    const rank = RISK_PRIORITY[lvl] ?? 99
    if (rank < bestRank) {
      bestRank = rank
      best = lvl
    }
  }
  return best
}

function makeMarkerIcon(color) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28"><circle cx="14" cy="14" r="10" fill="${color}" stroke="#ffffff" stroke-width="3"/></svg>`
  return {
    url: `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`,
  }
}

function makeRouteLabelIcon() {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12"><circle cx="6" cy="6" r="4" fill="#0d9488" stroke="#ffffff" stroke-width="2"/></svg>`
  return {
    url: `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`,
  }
}

function GoogleMapView({
  facilitySummaries,
  routeTransfers,
  selectedFacility,
  onSelectFacility,
  selectedTransfer,
  onSelectTransfer,
  onMapFailure,
}) {
  const status = useApiLoadingStatus()

  useEffect(() => {
    if (status === APILoadingStatus.FAILED || status === APILoadingStatus.AUTH_FAILURE) {
      onMapFailure()
    }
  }, [status, onMapFailure])

  useEffect(() => {
    const prevHandler = window.gm_authFailure
    window.gm_authFailure = () => {
      onMapFailure()
    }
    return () => {
      window.gm_authFailure = prevHandler
    }
  }, [onMapFailure])

  const defaultCenter = useMemo(() => {
    if (facilitySummaries.length === 0) return { lat: 28.6139, lng: 77.209 }
    const avgLat =
      facilitySummaries.reduce((sum, f) => sum + f.latitude, 0) / facilitySummaries.length
    const avgLng =
      facilitySummaries.reduce((sum, f) => sum + f.longitude, 0) / facilitySummaries.length
    return { lat: avgLat, lng: avgLng }
  }, [facilitySummaries])

  if (status === APILoadingStatus.LOADING || status === APILoadingStatus.NOT_LOADED) {
    return <LoadingState message="Loading Google Maps..." />
  }

  return (
    <div className="h-[460px] w-full overflow-hidden rounded-xl border border-slate-200 bg-slate-100 shadow-xs sm:h-[540px]">
      <Map
        defaultCenter={defaultCenter}
        defaultZoom={10}
        gestureHandling="greedy"
        disableDefaultUI={false}
        style={{ width: '100%', height: '100%' }}
      >
        {routeTransfers.map((tr) => (
          <Polyline
            key={`line-${tr._id}`}
            path={[
              { lat: tr.fromFac.latitude, lng: tr.fromFac.longitude },
              { lat: tr.toFac.latitude, lng: tr.toFac.longitude },
            ]}
            strokeColor={tr.arrives_after_stockout ? '#d97706' : '#0d9488'}
            strokeOpacity={0.85}
            strokeWeight={3.5}
            onClick={() => {
              onSelectFacility(null)
              onSelectTransfer(tr)
            }}
          />
        ))}

        {routeTransfers.map((tr) => {
          const midLat = (tr.fromFac.latitude + tr.toFac.latitude) / 2
          const midLng = (tr.fromFac.longitude + tr.toFac.longitude) / 2
          const distText = tr.distance_km != null ? `${tr.distance_km.toFixed(1)} km` : ''
          return (
            <Marker
              key={`mid-${tr._id}`}
              position={{ lat: midLat, lng: midLng }}
              icon={makeRouteLabelIcon()}
              label={{
                text: `${tr.quantity} ${tr.medicine_unit || 'u'} · ${distText}`,
                color: '#0f766e',
                fontSize: '11px',
                fontWeight: '700',
              }}
              onClick={() => {
                onSelectFacility(null)
                onSelectTransfer(tr)
              }}
            />
          )
        })}

        {facilitySummaries.map((fac) => {
          const hex = RISK_HEX_COLORS[fac.highestRisk] || '#64748b'
          const riskLabel = formatRiskLabel(fac.highestRisk)
          return (
            <Marker
              key={fac._id}
              position={{ lat: fac.latitude, lng: fac.longitude }}
              icon={makeMarkerIcon(hex)}
              label={{
                text: `${fac.name} (${riskLabel})`,
                color: '#0f172a',
                fontSize: '11px',
                fontWeight: '600',
              }}
              onClick={() => {
                onSelectTransfer(null)
                onSelectFacility(fac)
              }}
            />
          )
        })}

        {selectedFacility && (
          <InfoWindow
            position={{ lat: selectedFacility.latitude, lng: selectedFacility.longitude }}
            onCloseClick={() => onSelectFacility(null)}
          >
            <div className="max-w-xs space-y-1.5 p-1 text-xs text-slate-800">
              <p className="text-sm font-bold text-slate-900">{selectedFacility.name}</p>
              <p className="capitalize text-slate-500">
                {selectedFacility.type} ·{' '}
                {selectedFacility.has_cold_storage ? 'Cold storage' : 'Ambient only'}
              </p>
              <p>
                Highest risk: <strong>{formatRiskLabel(selectedFacility.highestRisk)}</strong>
              </p>
              <p>
                Critical: <strong>{selectedFacility.criticalCount}</strong> · Expiry risk units:{' '}
                <strong>{selectedFacility.expiryUnits}</strong>
              </p>
              {selectedFacility.topRisks.length > 0 && (
                <ul className="list-disc pl-4 text-[11px] text-slate-600">
                  {selectedFacility.topRisks.slice(0, 3).map((r) => (
                    <li key={`${r.facility_id}-${r.medicine_id}`}>
                      {r.medicine_name}: {r.level} (
                      {r.days_of_cover != null ? `${r.days_of_cover.toFixed(1)}d` : '—'})
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </InfoWindow>
        )}

        {selectedTransfer && (
          <InfoWindow
            position={{
              lat: (selectedTransfer.fromFac.latitude + selectedTransfer.toFac.latitude) / 2,
              lng: (selectedTransfer.fromFac.longitude + selectedTransfer.toFac.longitude) / 2,
            }}
            onCloseClick={() => onSelectTransfer(null)}
          >
            <div className="max-w-xs space-y-1.5 p-1 text-xs text-slate-800">
              <p className="text-sm font-bold text-slate-900">
                {selectedTransfer.medicine_name || selectedTransfer.medicine_id}
              </p>
              <p>
                {selectedTransfer.fromFac.name} → {selectedTransfer.toFac.name}
              </p>
              <p>
                Quantity:{' '}
                <strong>
                  {selectedTransfer.quantity} {selectedTransfer.medicine_unit || 'units'}
                </strong>{' '}
                · Distance:{' '}
                <strong>
                  {selectedTransfer.distance_km != null
                    ? `${selectedTransfer.distance_km.toFixed(1)} km`
                    : '—'}
                </strong>
              </p>
              <p>Arrival: {selectedTransfer.arrival_date || '—'}</p>
            </div>
          </InfoWindow>
        )}
      </Map>
    </div>
  )
}

export function MapPage() {
  const [facilities, setFacilities] = useState([])
  const [risks, setRisks] = useState([])
  const [transfers, setTransfers] = useState([])
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [mapFailed, setMapFailed] = useState(false)
  const [selectedFacility, setSelectedFacility] = useState(null)
  const [selectedTransfer, setSelectedTransfer] = useState(null)

  const refreshData = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true
    Promise.all([
      fetchFacilities({ page: 1, page_size: 200 }),
      fetchRisks({ page: 1, page_size: 200 }),
      fetchTransfers({ status: 'proposed', page: 1, page_size: 200 }),
    ])
      .then(([facRes, riskRes, trRes]) => {
        if (!active) return
        setFacilities(facRes.items)
        setRisks(riskRes.items)
        setTransfers(trRes.items)
        setError('')
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load facility map data'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [reloadTick])

  const facilitySummaries = useMemo(() => {
    const risksByFac = {}
    for (const r of risks) {
      if (!risksByFac[r.facility_id]) risksByFac[r.facility_id] = []
      risksByFac[r.facility_id].push(r)
    }

    return facilities.map((f) => {
      const facRisks = risksByFac[f._id] || []
      const topLevel = highestRisk(facRisks.map((r) => r.level))
      const criticalCount = facRisks.filter((r) => r.level === 'Critical').length
      const highCount = facRisks.filter((r) => r.level === 'High').length
      const expiryUnits = facRisks.reduce((acc, r) => acc + (r.expiry_units || 0), 0)
      const topRisks = facRisks.filter((r) => r.level !== 'OK' || (r.expiry_units || 0) > 0)

      return {
        ...f,
        highestRisk: topLevel,
        criticalCount,
        highCount,
        expiryUnits,
        topRisks,
      }
    })
  }, [facilities, risks])

  const routeTransfers = useMemo(() => {
    const facMap = Object.fromEntries(facilitySummaries.map((f) => [f._id, f]))
    return transfers
      .map((tr) => ({
        ...tr,
        fromFac: facMap[tr.from_id],
        toFac: facMap[tr.to_id],
      }))
      .filter((tr) => tr.fromFac && tr.toFac)
  }, [transfers, facilitySummaries])

  const useFallbackList = !MAPS_API_KEY || mapFailed

  if (loading) {
    return <LoadingState message="Loading facilities and transfer routes..." />
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Network Map</h1>
          <p className="mt-1 text-sm text-slate-600">
            Facilities colored and labeled by highest risk, with proposed transfer routes.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge label="Critical" tone="critical" />
          <StatusBadge label="High" tone="high" />
          <StatusBadge label="Watch" tone="watch" />
          <StatusBadge label="OK" tone="ok" />
        </div>
      </div>

      <ErrorBanner message={error} onRetry={refreshData} />

      {useFallbackList && (
        <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
          {!MAPS_API_KEY
            ? 'Google Maps API key (VITE_GOOGLE_MAPS_API_KEY) is not configured — showing the facility & route list instead.'
            : 'Google Maps failed to load or authenticate — showing the facility & route list instead.'}
        </div>
      )}

      {facilitySummaries.length === 0 ? (
        <EmptyState title="No facilities found" />
      ) : (
        <>
          {!useFallbackList && (
            <APIProvider apiKey={MAPS_API_KEY}>
              <GoogleMapView
                facilitySummaries={facilitySummaries}
                routeTransfers={routeTransfers}
                selectedFacility={selectedFacility}
                onSelectFacility={setSelectedFacility}
                selectedTransfer={selectedTransfer}
                onSelectTransfer={setSelectedTransfer}
                onMapFailure={() => setMapFailed(true)}
              />
            </APIProvider>
          )}

          {/* Selected facility details panel */}
          {selectedFacility && (
            <section className="rounded-xl border border-teal-200 bg-white p-5 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">{selectedFacility.name}</h2>
                  <p className="text-xs capitalize text-slate-500">
                    {selectedFacility.type} ·{' '}
                    {selectedFacility.has_cold_storage ? 'Cold storage' : 'Ambient only'} ·{' '}
                    {selectedFacility.latitude.toFixed(4)}, {selectedFacility.longitude.toFixed(4)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusBadge
                    label={formatRiskLabel(selectedFacility.highestRisk)}
                    tone={getRiskTone(selectedFacility.highestRisk)}
                  />
                  <button
                    type="button"
                    onClick={() => setSelectedFacility(null)}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50"
                  >
                    Close
                  </button>
                </div>
              </div>

              {selectedFacility.topRisks.length > 0 ? (
                <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {selectedFacility.topRisks.slice(0, 6).map((r) => (
                    <Link
                      key={`${r.facility_id}-${r.medicine_id}`}
                      to={`/medicines/${r.facility_id}/${r.medicine_id}`}
                      className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs hover:border-teal-500"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">{r.medicine_name}</span>
                        <StatusBadge label={r.level} tone={getRiskTone(r.level)} />
                      </div>
                      <p className="mt-1 text-slate-600">
                        Cover: {r.days_of_cover != null ? `${r.days_of_cover.toFixed(1)}d` : '—'} ·
                        Expiry risk: {r.expiry_units}
                      </p>
                    </Link>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-xs text-slate-500">
                  No shortage or expiry alerts at this facility.
                </p>
              )}
            </section>
          )}

          {/* Facility List (primary when Maps unavailable, companion directory otherwise) */}
          <section className="space-y-3">
            <h2 className="text-lg font-bold text-slate-900">
              Facilities ({facilitySummaries.length})
            </h2>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {facilitySummaries.map((fac) => (
                <button
                  key={fac._id}
                  type="button"
                  onClick={() => setSelectedFacility(fac)}
                  className={`rounded-xl border bg-white p-4 text-left shadow-xs transition hover:border-teal-500 ${
                    selectedFacility?._id === fac._id ? 'border-teal-600 ring-1 ring-teal-600' : 'border-slate-200'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-semibold text-slate-900">{fac.name}</p>
                      <p className="text-xs capitalize text-slate-500">
                        {fac.type} · {fac.has_cold_storage ? 'Cold storage' : 'Ambient'}
                      </p>
                    </div>
                    <StatusBadge
                      label={formatRiskLabel(fac.highestRisk)}
                      tone={getRiskTone(fac.highestRisk)}
                    />
                  </div>
                  <div className="mt-3 flex flex-wrap gap-3 text-xs text-slate-600">
                    <span>
                      Critical: <strong className="text-rose-700">{fac.criticalCount}</strong>
                    </span>
                    <span>
                      High: <strong className="text-amber-700">{fac.highCount}</strong>
                    </span>
                    <span>
                      Expiry units: <strong>{fac.expiryUnits}</strong>
                    </span>
                  </div>
                  <p className="mt-2 font-mono text-[11px] text-slate-400">
                    {fac.latitude.toFixed(4)}, {fac.longitude.toFixed(4)}
                  </p>
                </button>
              ))}
            </div>
          </section>

          {/* Proposed Transfer Routes List */}
          <section className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-lg font-bold text-slate-900">
                Proposed Transfer Routes ({routeTransfers.length})
              </h2>
              <Link to="/transfers" className="text-xs font-semibold text-teal-700 hover:underline">
                Open Transfers →
              </Link>
            </div>
            {routeTransfers.length === 0 ? (
              <EmptyState title="No proposed transfer routes" />
            ) : (
              <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
                <div className="overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                    <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <tr>
                        <th className="px-4 py-3">Medicine</th>
                        <th className="px-4 py-3">Route</th>
                        <th className="px-4 py-3 text-right">Quantity</th>
                        <th className="px-4 py-3 text-right">Distance</th>
                        <th className="px-4 py-3">Arrival</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {routeTransfers.map((tr) => (
                        <tr key={tr._id} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3 font-medium text-slate-900">
                            {tr.medicine_name || tr.medicine_id}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {tr.fromFac.name} <span className="text-teal-600">→</span> {tr.toFac.name}
                          </td>
                          <td className="px-4 py-3 text-right font-semibold text-slate-900">
                            {tr.quantity} {tr.medicine_unit || 'units'}
                          </td>
                          <td className="px-4 py-3 text-right text-slate-600">
                            {tr.distance_km != null ? `${tr.distance_km.toFixed(1)} km` : '—'}
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-600">
                            {tr.arrival_date || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
