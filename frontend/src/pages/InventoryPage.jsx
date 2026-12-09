import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getApiErrorMessage } from '../api/client'
import {
  createBatch,
  fetchFacilities,
  fetchInventory,
  fetchMedicines,
  updateBatchStock,
} from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { Modal } from '../components/ui/Modal'
import { Pagination } from '../components/ui/Pagination'
import { StatusBadge } from '../components/ui/StatusBadge'
import { formatRiskLabel, getRiskTone } from '../components/ui/riskHelpers'
import { useAuth } from '../context/authState'

const PAGE_SIZE = 20

function getExpiryBadge(expiryDateStr) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const exp = new Date(`${expiryDateStr}T00:00:00`)
  const diffDays = Math.ceil((exp.getTime() - today.getTime()) / (1000 * 60 * 60 * 24))

  if (diffDays <= 0) {
    return { label: 'Expired', tone: 'critical', days: diffDays }
  }
  if (diffDays <= 30) {
    return { label: `Expiring (${diffDays}d)`, tone: 'high', days: diffDays }
  }
  if (diffDays <= 90) {
    return { label: `Watch (${diffDays}d)`, tone: 'watch', days: diffDays }
  }
  return { label: `Healthy (${diffDays}d)`, tone: 'ok', days: diffDays }
}

export function InventoryPage() {
  const { user } = useAuth()
  const canEditStock = user?.role === 'pharmacist' || user?.role === 'admin'
  const isPharmacist = user?.role === 'pharmacist'

  const [facilities, setFacilities] = useState([])
  const [medicines, setMedicines] = useState([])

  const [search, setSearch] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('')
  const [medicineFilter, setMedicineFilter] = useState('')
  const [expiryFilter, setExpiryFilter] = useState('')
  const [inStockOnly, setInStockOnly] = useState(false)
  const [page, setPage] = useState(1)

  const [inventoryData, setInventoryData] = useState({ items: [], total: 0, pages: 0 })
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  // Stock update modal
  const [editingBatch, setEditingBatch] = useState(null)
  const [stockMode, setStockMode] = useState('absolute')
  const [stockQtyInput, setStockQtyInput] = useState('')
  const [stockExpiryInput, setStockExpiryInput] = useState('')
  const [stockSaving, setStockSaving] = useState(false)
  const [stockError, setStockError] = useState('')

  // Add batch modal
  const [addOpen, setAddOpen] = useState(false)
  const [newBatch, setNewBatch] = useState({
    facility_id: '',
    medicine_id: '',
    batch_no: '',
    quantity: '',
    expiry_date: '',
  })
  const [addSaving, setAddSaving] = useState(false)
  const [addError, setAddError] = useState('')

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
      .catch(() => {
        // Non-fatal for filter dropdowns; main inventory fetch surfaces errors
      })
    return () => {
      active = false
    }
  }, [])

  const refreshInventory = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true

    async function fetchList() {
      try {
        const params = {
          page,
          page_size: PAGE_SIZE,
          in_stock_only: inStockOnly,
        }
        if (search.trim()) params.search = search.trim()
        if (!isPharmacist && facilityFilter) params.facility_id = facilityFilter
        if (medicineFilter) params.medicine_id = medicineFilter
        if (expiryFilter !== '') params.expiring_within_days = Number(expiryFilter)

        const data = await fetchInventory(params)
        if (active) {
          setInventoryData(data)
          setError('')
        }
      } catch (err) {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load inventory'))
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    fetchList()
    return () => {
      active = false
    }
  }, [page, search, facilityFilter, medicineFilter, expiryFilter, inStockOnly, isPharmacist, reloadTick])

  function openEditModal(batch) {
    setEditingBatch(batch)
    setStockMode('absolute')
    setStockQtyInput(String(batch.quantity))
    setStockExpiryInput(batch.expiry_date)
    setStockError('')
  }

  async function handleSaveStock(e) {
    e.preventDefault()
    if (!editingBatch) return
    setStockSaving(true)
    setStockError('')
    try {
      const payload = {}
      const numericVal = Number(stockQtyInput)
      if (!Number.isInteger(numericVal)) {
        setStockError('Quantity value must be an integer')
        setStockSaving(false)
        return
      }
      if (stockMode === 'absolute') {
        payload.quantity = numericVal
      } else {
        payload.quantity_delta = numericVal
      }
      if (stockExpiryInput && stockExpiryInput !== editingBatch.expiry_date) {
        payload.expiry_date = stockExpiryInput
      }
      await updateBatchStock(editingBatch._id, payload)
      setEditingBatch(null)
      refreshInventory()
    } catch (err) {
      setStockError(getApiErrorMessage(err, 'Failed to update stock'))
    } finally {
      setStockSaving(false)
    }
  }

  function openAddModal() {
    setNewBatch({
      facility_id: isPharmacist ? user?.facility_id || '' : facilities[0]?._id || '',
      medicine_id: medicines[0]?._id || '',
      batch_no: '',
      quantity: '',
      expiry_date: '',
    })
    setAddError('')
    setAddOpen(true)
  }

  async function handleCreateBatch(e) {
    e.preventDefault()
    setAddSaving(true)
    setAddError('')
    try {
      await createBatch({
        facility_id: newBatch.facility_id,
        medicine_id: newBatch.medicine_id,
        batch_no: newBatch.batch_no.trim(),
        quantity: Number(newBatch.quantity),
        reserved: 0,
        expiry_date: newBatch.expiry_date,
      })
      setAddOpen(false)
      setPage(1)
      refreshInventory()
    } catch (err) {
      setAddError(getApiErrorMessage(err, 'Failed to add batch'))
    } finally {
      setAddSaving(false)
    }
  }

  const totalUnits = inventoryData.items.reduce((acc, item) => acc + item.quantity, 0)
  const totalReserved = inventoryData.items.reduce((acc, item) => acc + item.reserved, 0)
  const expiringSoonCount = inventoryData.items.filter(
    (item) => getExpiryBadge(item.expiry_date).days <= 30,
  ).length

  const ownFacilityName = isPharmacist
    ? facilities.find((f) => f._id === user?.facility_id)?.name || user?.facility_id
    : null

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Inventory</h1>
          <p className="mt-1 text-sm text-slate-600">
            Batch-level stock, reservations, and expiry tracking
            {ownFacilityName ? ` · Scoped to ${ownFacilityName}` : ''}
          </p>
        </div>
        {canEditStock && (
          <button
            type="button"
            onClick={openAddModal}
            className="inline-flex items-center justify-center rounded-xl bg-teal-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs hover:bg-teal-700"
          >
            + Add Batch
          </button>
        )}
      </div>

      {/* Filters */}
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="lg:col-span-2">
            <label htmlFor="inv-search" className="block text-xs font-medium text-slate-600">
              Search batch, medicine, or facility
            </label>
            <input
              id="inv-search"
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value)
                setPage(1)
              }}
              placeholder="e.g. Amoxicillin or B-M-01..."
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            />
          </div>

          {!isPharmacist && (
            <div>
              <label htmlFor="inv-fac" className="block text-xs font-medium text-slate-600">
                Facility
              </label>
              <select
                id="inv-fac"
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
          )}

          <div>
            <label htmlFor="inv-med" className="block text-xs font-medium text-slate-600">
              Medicine
            </label>
            <select
              id="inv-med"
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

          <div>
            <label htmlFor="inv-exp" className="block text-xs font-medium text-slate-600">
              Expiry window
            </label>
            <select
              id="inv-exp"
              value={expiryFilter}
              onChange={(e) => {
                setExpiryFilter(e.target.value)
                setPage(1)
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            >
              <option value="">All expiry dates</option>
              <option value="30">Within 30 days</option>
              <option value="90">Within 90 days</option>
              <option value="180">Within 180 days</option>
            </select>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
          <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={inStockOnly}
              onChange={(e) => {
                setInStockOnly(e.target.checked)
                setPage(1)
              }}
              className="h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
            />
            In stock only (quantity &gt; 0)
          </label>

          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
            <span>
              Page units: <strong className="text-slate-900">{totalUnits}</strong>
            </span>
            <span>
              Reserved: <strong className="text-slate-900">{totalReserved}</strong>
            </span>
            <span>
              Expiring ≤ 30d: <strong className="text-amber-700">{expiringSoonCount}</strong>
            </span>
          </div>
        </div>
      </section>

      <ErrorBanner message={error} onRetry={refreshInventory} />

      {loading ? (
        <LoadingState message="Loading batch inventory..." />
      ) : inventoryData.items.length === 0 ? (
        <EmptyState
          title="No inventory batches found"
          description="Try clearing your search or filters, or upload a CSV file from Data & Settings."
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
                  <th className="px-4 py-3">Batch</th>
                  <th className="px-4 py-3 text-right">Qty</th>
                  <th className="px-4 py-3 text-right">Reserved</th>
                  <th className="px-4 py-3 text-right">Available</th>
                  <th className="px-4 py-3">Expiry</th>
                  <th className="px-4 py-3">Days of Cover</th>
                  <th className="px-4 py-3">Risk</th>
                  {canEditStock && <th className="px-4 py-3 text-right">Action</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {inventoryData.items.map((item) => {
                  const expBadge = getExpiryBadge(item.expiry_date)
                  return (
                    <tr key={item._id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <Link
                          to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                          className="font-medium text-slate-900 hover:text-teal-700"
                        >
                          {item.medicine_name || item.medicine_id}
                        </Link>
                        <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                          <span>{item.medicine_unit || 'units'}</span>
                          {item.cold_chain && <StatusBadge label="Cold Chain" tone="watch" />}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-slate-700">
                        {item.facility_name || item.facility_id}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-700">{item.batch_no}</td>
                      <td className="px-4 py-3 text-right font-semibold text-slate-900">
                        {item.quantity}
                      </td>
                      <td className="px-4 py-3 text-right text-slate-600">{item.reserved}</td>
                      <td className="px-4 py-3 text-right font-semibold text-teal-700">
                        {item.available}
                      </td>
                      <td className="px-4 py-3">
                        <div className="text-xs text-slate-700">{item.expiry_date}</div>
                        <div className="mt-1">
                          <StatusBadge label={expBadge.label} tone={expBadge.tone} />
                        </div>
                      </td>
                      <td className="px-4 py-3 text-xs font-medium text-slate-700">
                        {item.days_of_cover != null ? `${item.days_of_cover.toFixed(1)}d` : '—'}
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge
                          label={formatRiskLabel(item.risk_level)}
                          tone={getRiskTone(item.risk_level)}
                        />
                      </td>
                      {canEditStock && (
                        <td className="px-4 py-3 text-right">
                          <button
                            type="button"
                            onClick={() => openEditModal(item)}
                            className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                          >
                            Update
                          </button>
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile card list */}
          <div className="divide-y divide-slate-200 md:hidden">
            {inventoryData.items.map((item) => {
              const expBadge = getExpiryBadge(item.expiry_date)
              return (
                <div key={item._id} className="space-y-3 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <Link
                        to={`/medicines/${item.facility_id}/${item.medicine_id}`}
                        className="font-semibold text-slate-900 hover:text-teal-700"
                      >
                        {item.medicine_name || item.medicine_id}
                      </Link>
                      <p className="text-xs text-slate-500">
                        {item.facility_name || item.facility_id} ·{' '}
                        <span className="font-mono">{item.batch_no}</span>
                      </p>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <StatusBadge
                        label={formatRiskLabel(item.risk_level)}
                        tone={getRiskTone(item.risk_level)}
                      />
                      <StatusBadge label={expBadge.label} tone={expBadge.tone} />
                    </div>
                  </div>

                  <div className="grid grid-cols-4 gap-2 rounded-lg bg-slate-50 p-2.5 text-center text-xs">
                    <div>
                      <p className="text-slate-500">Qty</p>
                      <p className="font-semibold text-slate-900">{item.quantity}</p>
                    </div>
                    <div>
                      <p className="text-slate-500">Reserved</p>
                      <p className="font-semibold text-slate-700">{item.reserved}</p>
                    </div>
                    <div>
                      <p className="text-slate-500">Available</p>
                      <p className="font-semibold text-teal-700">{item.available}</p>
                    </div>
                    <div>
                      <p className="text-slate-500">Cover</p>
                      <p className="font-semibold text-slate-800">
                        {item.days_of_cover != null ? `${item.days_of_cover.toFixed(1)}d` : '—'}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between text-xs text-slate-500">
                    <span>
                      Expiry: {item.expiry_date}
                      {item.cold_chain ? ' · Cold Chain' : ''}
                    </span>
                    {canEditStock && (
                      <button
                        type="button"
                        onClick={() => openEditModal(item)}
                        className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-100"
                      >
                        Update
                      </button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          <Pagination
            page={page}
            pages={inventoryData.pages}
            total={inventoryData.total}
            pageSize={PAGE_SIZE}
            onPageChange={setPage}
          />
        </div>
      )}

      {/* Update Stock Modal */}
      <Modal
        open={Boolean(editingBatch)}
        title={`Update Stock · ${editingBatch?.batch_no || ''}`}
        onClose={() => setEditingBatch(null)}
      >
        {editingBatch && (
          <form onSubmit={handleSaveStock} className="space-y-4">
            <ErrorBanner message={stockError} />
            <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
              <p className="font-semibold text-slate-800">{editingBatch.medicine_name}</p>
              <p className="mt-0.5">
                Current quantity: <strong>{editingBatch.quantity}</strong> · Reserved:{' '}
                <strong>{editingBatch.reserved}</strong>
              </p>
            </div>

            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => {
                  setStockMode('absolute')
                  setStockQtyInput(String(editingBatch.quantity))
                }}
                className={`flex-1 rounded-lg border px-3 py-2 text-xs font-semibold ${
                  stockMode === 'absolute'
                    ? 'border-teal-600 bg-teal-50 text-teal-800'
                    : 'border-slate-300 text-slate-600'
                }`}
              >
                Set Quantity
              </button>
              <button
                type="button"
                onClick={() => {
                  setStockMode('delta')
                  setStockQtyInput('0')
                }}
                className={`flex-1 rounded-lg border px-3 py-2 text-xs font-semibold ${
                  stockMode === 'delta'
                    ? 'border-teal-600 bg-teal-50 text-teal-800'
                    : 'border-slate-300 text-slate-600'
                }`}
              >
                Adjust (+/-)
              </button>
            </div>

            <div>
              <label htmlFor="stock-qty" className="block text-sm font-medium text-slate-700">
                {stockMode === 'absolute' ? 'New total quantity' : 'Quantity adjustment (e.g. +20 or -5)'}
              </label>
              <input
                id="stock-qty"
                type="number"
                required
                value={stockQtyInput}
                onChange={(e) => setStockQtyInput(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="stock-exp" className="block text-sm font-medium text-slate-700">
                Expiry date
              </label>
              <input
                id="stock-exp"
                type="date"
                required
                value={stockExpiryInput}
                onChange={(e) => setStockExpiryInput(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingBatch(null)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={stockSaving}
                className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
              >
                {stockSaving ? 'Saving...' : 'Save changes'}
              </button>
            </div>
          </form>
        )}
      </Modal>

      {/* Add Batch Modal */}
      <Modal open={addOpen} title="Add New Batch" onClose={() => setAddOpen(false)}>
        <form onSubmit={handleCreateBatch} className="space-y-4">
          <ErrorBanner message={addError} />

          {!isPharmacist && (
            <div>
              <label htmlFor="add-fac" className="block text-sm font-medium text-slate-700">
                Facility
              </label>
              <select
                id="add-fac"
                required
                value={newBatch.facility_id}
                onChange={(e) => setNewBatch((prev) => ({ ...prev, facility_id: e.target.value }))}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                {facilities.map((f) => (
                  <option key={f._id} value={f._id}>
                    {f.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div>
            <label htmlFor="add-med" className="block text-sm font-medium text-slate-700">
              Medicine
            </label>
            <select
              id="add-med"
              required
              value={newBatch.medicine_id}
              onChange={(e) => setNewBatch((prev) => ({ ...prev, medicine_id: e.target.value }))}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              {medicines.map((m) => (
                <option key={m._id} value={m._id}>
                  {m.name}
                </option>
              ))}
            </select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="add-batch-no" className="block text-sm font-medium text-slate-700">
                Batch number
              </label>
              <input
                id="add-batch-no"
                type="text"
                required
                value={newBatch.batch_no}
                onChange={(e) => setNewBatch((prev) => ({ ...prev, batch_no: e.target.value }))}
                placeholder="B-2026-01"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label htmlFor="add-qty" className="block text-sm font-medium text-slate-700">
                Quantity
              </label>
              <input
                id="add-qty"
                type="number"
                min={0}
                required
                value={newBatch.quantity}
                onChange={(e) => setNewBatch((prev) => ({ ...prev, quantity: e.target.value }))}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
          </div>

          <div>
            <label htmlFor="add-exp" className="block text-sm font-medium text-slate-700">
              Expiry date
            </label>
            <input
              id="add-exp"
              type="date"
              required
              value={newBatch.expiry_date}
              onChange={(e) => setNewBatch((prev) => ({ ...prev, expiry_date: e.target.value }))}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setAddOpen(false)}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={addSaving}
              className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
            >
              {addSaving ? 'Creating...' : 'Create batch'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
