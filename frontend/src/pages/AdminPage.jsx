import { useCallback, useEffect, useState } from 'react'
import { getApiErrorMessage } from '../api/client'
import {
  createAdminFacility,
  createAdminMedicine,
  createAdminUser,
  deleteAdminFacility,
  deleteAdminMedicine,
  deleteAdminUser,
  fetchAdminUsers,
  fetchFacilities,
  fetchMedicines,
  updateAdminFacility,
  updateAdminMedicine,
  updateAdminUser,
} from '../api/services'
import { EmptyState } from '../components/ui/EmptyState'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { Modal } from '../components/ui/Modal'
import { StatusBadge } from '../components/ui/StatusBadge'
import { ROLE_LABELS, useAuth } from '../context/authState'

const TABS = [
  { id: 'users', label: 'Users' },
  { id: 'facilities', label: 'Facilities' },
  { id: 'medicines', label: 'Medicines' },
]

export function AdminPage() {
  const { user: currentUser } = useAuth()
  const [activeTab, setActiveTab] = useState('users')
  const [reloadTick, setReloadTick] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [users, setUsers] = useState([])
  const [facilities, setFacilities] = useState([])
  const [medicines, setMedicines] = useState([])

  // Modal state
  const [modalKind, setModalKind] = useState(null) // 'user' | 'facility' | 'medicine' | null
  const [editingId, setEditingId] = useState(null)
  const [formState, setFormState] = useState({})
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')

  const refreshAll = useCallback(() => {
    setLoading(true)
    setError('')
    setReloadTick((t) => t + 1)
  }, [])

  useEffect(() => {
    let active = true

    Promise.all([
      fetchAdminUsers({ page: 1, page_size: 200 }),
      fetchFacilities({ page: 1, page_size: 200 }),
      fetchMedicines({ page: 1, page_size: 200 }),
    ])
      .then(([usersRes, facRes, medRes]) => {
        if (!active) return
        setUsers(usersRes.items)
        setFacilities(facRes.items)
        setMedicines(medRes.items)
        setError('')
      })
      .catch((err) => {
        if (active) {
          setError(getApiErrorMessage(err, 'Failed to load admin records'))
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [reloadTick])

  function openUserModal(existing = null) {
    setModalKind('user')
    setEditingId(existing?._id || null)
    setFormError('')
    setFormState(
      existing
        ? {
            name: existing.name,
            email: existing.email,
            role: existing.role,
            facility_id: existing.facility_id || facilities[0]?._id || '',
            password: '',
          }
        : {
            name: '',
            email: '',
            role: 'pharmacist',
            facility_id: facilities[0]?._id || '',
            password: '',
          },
    )
  }

  function openFacilityModal(existing = null) {
    setModalKind('facility')
    setEditingId(existing?._id || null)
    setFormError('')
    setFormState(
      existing
        ? {
            name: existing.name,
            type: existing.type,
            latitude: String(existing.latitude),
            longitude: String(existing.longitude),
            has_cold_storage: Boolean(existing.has_cold_storage),
          }
        : {
            name: '',
            type: 'clinic',
            latitude: '28.6139',
            longitude: '77.2090',
            has_cold_storage: false,
          },
    )
  }

  function openMedicineModal(existing = null) {
    setModalKind('medicine')
    setEditingId(existing?._id || null)
    setFormError('')
    setFormState(
      existing
        ? {
            name: existing.name,
            form: existing.form,
            unit: existing.unit,
            pack_size: String(existing.pack_size),
            lead_time_days: String(existing.lead_time_days),
            cold_chain: Boolean(existing.cold_chain),
          }
        : {
            name: '',
            form: 'tablet',
            unit: 'tablets',
            pack_size: '100',
            lead_time_days: '7',
            cold_chain: false,
          },
    )
  }

  async function handleSaveModal(e) {
    e.preventDefault()
    setSaving(true)
    setFormError('')
    try {
      if (modalKind === 'user') {
        const payload = {
          name: formState.name,
          email: formState.email,
          role: formState.role,
          facility_id: formState.role === 'pharmacist' ? formState.facility_id : null,
        }
        if (editingId) {
          if (formState.password.trim()) payload.password = formState.password
          await updateAdminUser(editingId, payload)
        } else {
          payload.password = formState.password
          await createAdminUser(payload)
        }
      } else if (modalKind === 'facility') {
        const payload = {
          name: formState.name,
          type: formState.type,
          latitude: Number(formState.latitude),
          longitude: Number(formState.longitude),
          has_cold_storage: Boolean(formState.has_cold_storage),
        }
        if (editingId) {
          await updateAdminFacility(editingId, payload)
        } else {
          await createAdminFacility(payload)
        }
      } else if (modalKind === 'medicine') {
        const payload = {
          name: formState.name,
          form: formState.form,
          unit: formState.unit,
          pack_size: Number(formState.pack_size),
          lead_time_days: Number(formState.lead_time_days),
          cold_chain: Boolean(formState.cold_chain),
        }
        if (editingId) {
          await updateAdminMedicine(editingId, payload)
        } else {
          await createAdminMedicine(payload)
        }
      }
      setModalKind(null)
      refreshAll()
    } catch (err) {
      setFormError(getApiErrorMessage(err, 'Failed to save changes'))
    } finally {
      setSaving(false)
    }
  }

  async function handleDelete(kind, id) {
    setError('')
    try {
      if (kind === 'user') await deleteAdminUser(id)
      if (kind === 'facility') await deleteAdminFacility(id)
      if (kind === 'medicine') await deleteAdminMedicine(id)
      refreshAll()
    } catch (err) {
      setError(getApiErrorMessage(err, `Failed to delete ${kind}`))
    }
  }

  const facilityMap = Object.fromEntries(facilities.map((f) => [f._id, f.name]))

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Admin Management</h1>
          <p className="mt-1 text-sm text-slate-600">
            Manage platform users, healthcare facilities, and essential medicines.
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            if (activeTab === 'users') openUserModal()
            if (activeTab === 'facilities') openFacilityModal()
            if (activeTab === 'medicines') openMedicineModal()
          }}
          className="inline-flex items-center justify-center rounded-xl bg-teal-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs hover:bg-teal-700"
        >
          + New {activeTab === 'users' ? 'User' : activeTab === 'facilities' ? 'Facility' : 'Medicine'}
        </button>
      </div>

      {/* Tabs */}
      <div className="flex gap-2 border-b border-slate-200">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id)}
            className={`border-b-2 px-4 py-2.5 text-sm font-semibold transition-colors ${
              activeTab === tab.id
                ? 'border-teal-600 text-teal-700'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <ErrorBanner message={error} onRetry={refreshAll} />

      {loading ? (
        <LoadingState message="Loading records..." />
      ) : activeTab === 'users' ? (
        users.length === 0 ? (
          <EmptyState title="No users found" />
        ) : (
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
            <div className="hidden overflow-x-auto md:block">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Name</th>
                    <th className="px-4 py-3">Email</th>
                    <th className="px-4 py-3">Role</th>
                    <th className="px-4 py-3">Facility</th>
                    <th className="px-4 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {users.map((u) => (
                    <tr key={u._id}>
                      <td className="px-4 py-3 font-medium text-slate-900">{u.name}</td>
                      <td className="px-4 py-3 text-slate-600">{u.email}</td>
                      <td className="px-4 py-3">
                        <StatusBadge label={ROLE_LABELS[u.role] || u.role} tone="info" />
                      </td>
                      <td className="px-4 py-3 text-slate-600">
                        {u.facility_id ? facilityMap[u.facility_id] || u.facility_id : 'All'}
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap space-x-2">
                        <button
                          type="button"
                          onClick={() => openUserModal(u)}
                          className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          disabled={u._id === currentUser?._id}
                          onClick={() => handleDelete('user', u._id)}
                          className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="divide-y divide-slate-200 md:hidden">
              {users.map((u) => (
                <div key={u._id} className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-semibold text-slate-900">{u.name}</p>
                      <p className="text-xs text-slate-500">{u.email}</p>
                    </div>
                    <StatusBadge label={ROLE_LABELS[u.role] || u.role} tone="info" />
                  </div>
                  <div className="flex items-center justify-between text-xs text-slate-600">
                    <span>{u.facility_id ? facilityMap[u.facility_id] || u.facility_id : 'All facilities'}</span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => openUserModal(u)}
                        className="rounded-lg border border-slate-300 px-2.5 py-1 font-semibold text-slate-700"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        disabled={u._id === currentUser?._id}
                        onClick={() => handleDelete('user', u._id)}
                        className="rounded-lg border border-rose-200 px-2.5 py-1 font-semibold text-rose-700 disabled:opacity-40"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )
      ) : activeTab === 'facilities' ? (
        facilities.length === 0 ? (
          <EmptyState title="No facilities found" />
        ) : (
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
            <div className="hidden overflow-x-auto md:block">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Facility</th>
                    <th className="px-4 py-3">Type</th>
                    <th className="px-4 py-3">Coordinates</th>
                    <th className="px-4 py-3">Cold Storage</th>
                    <th className="px-4 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {facilities.map((f) => (
                    <tr key={f._id}>
                      <td className="px-4 py-3 font-medium text-slate-900">{f.name}</td>
                      <td className="px-4 py-3 capitalize text-slate-600">{f.type}</td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-600">
                        {f.latitude.toFixed(4)}, {f.longitude.toFixed(4)}
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge
                          label={f.has_cold_storage ? 'Cold Storage' : 'Ambient Only'}
                          tone={f.has_cold_storage ? 'watch' : 'neutral'}
                        />
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap space-x-2">
                        <button
                          type="button"
                          onClick={() => openFacilityModal(f)}
                          className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDelete('facility', f._id)}
                          className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                        >
                          Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="divide-y divide-slate-200 md:hidden">
              {facilities.map((f) => (
                <div key={f._id} className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-semibold text-slate-900">{f.name}</p>
                      <p className="text-xs capitalize text-slate-500">
                        {f.type} · {f.latitude.toFixed(4)}, {f.longitude.toFixed(4)}
                      </p>
                    </div>
                    <StatusBadge
                      label={f.has_cold_storage ? 'Cold Storage' : 'Ambient Only'}
                      tone={f.has_cold_storage ? 'watch' : 'neutral'}
                    />
                  </div>
                  <div className="flex justify-end gap-2 text-xs">
                    <button
                      type="button"
                      onClick={() => openFacilityModal(f)}
                      className="rounded-lg border border-slate-300 px-2.5 py-1 font-semibold text-slate-700"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDelete('facility', f._id)}
                      className="rounded-lg border border-rose-200 px-2.5 py-1 font-semibold text-rose-700"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )
      ) : medicines.length === 0 ? (
        <EmptyState title="No medicines found" />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Medicine</th>
                  <th className="px-4 py-3">Form & Unit</th>
                  <th className="px-4 py-3 text-right">Pack Size</th>
                  <th className="px-4 py-3 text-right">Lead Time</th>
                  <th className="px-4 py-3">Storage</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {medicines.map((m) => (
                  <tr key={m._id}>
                    <td className="px-4 py-3 font-medium text-slate-900">{m.name}</td>
                    <td className="px-4 py-3 text-slate-600">
                      {m.form} ({m.unit})
                    </td>
                    <td className="px-4 py-3 text-right text-slate-700">{m.pack_size}</td>
                    <td className="px-4 py-3 text-right text-slate-700">{m.lead_time_days}d</td>
                    <td className="px-4 py-3">
                      <StatusBadge
                        label={m.cold_chain ? 'Cold Chain' : 'Ambient'}
                        tone={m.cold_chain ? 'watch' : 'neutral'}
                      />
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap space-x-2">
                      <button
                        type="button"
                        onClick={() => openMedicineModal(m)}
                        className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete('medicine', m._id)}
                        className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="divide-y divide-slate-200 md:hidden">
            {medicines.map((m) => (
              <div key={m._id} className="space-y-2 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-semibold text-slate-900">{m.name}</p>
                    <p className="text-xs text-slate-500">
                      {m.form} ({m.unit}) · Pack {m.pack_size} · Lead {m.lead_time_days}d
                    </p>
                  </div>
                  <StatusBadge
                    label={m.cold_chain ? 'Cold Chain' : 'Ambient'}
                    tone={m.cold_chain ? 'watch' : 'neutral'}
                  />
                </div>
                <div className="flex justify-end gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => openMedicineModal(m)}
                    className="rounded-lg border border-slate-300 px-2.5 py-1 font-semibold text-slate-700"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete('medicine', m._id)}
                    className="rounded-lg border border-rose-200 px-2.5 py-1 font-semibold text-rose-700"
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Shared Create/Edit Modal */}
      <Modal
        open={Boolean(modalKind)}
        title={`${editingId ? 'Edit' : 'Create'} ${
          modalKind === 'user' ? 'User' : modalKind === 'facility' ? 'Facility' : 'Medicine'
        }`}
        onClose={() => setModalKind(null)}
      >
        <form onSubmit={handleSaveModal} className="space-y-4">
          <ErrorBanner message={formError} />

          {modalKind === 'user' && (
            <>
              <div>
                <label className="block text-sm font-medium text-slate-700">Name</label>
                <input
                  type="text"
                  required
                  value={formState.name || ''}
                  onChange={(e) => setFormState((p) => ({ ...p, name: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700">Email</label>
                <input
                  type="email"
                  required
                  value={formState.email || ''}
                  onChange={(e) => setFormState((p) => ({ ...p, email: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700">Role</label>
                <select
                  value={formState.role || 'pharmacist'}
                  onChange={(e) => setFormState((p) => ({ ...p, role: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value="district_officer">District Supply Officer</option>
                  <option value="pharmacist">Facility Pharmacist</option>
                  <option value="admin">Admin</option>
                </select>
              </div>
              {formState.role === 'pharmacist' && (
                <div>
                  <label className="block text-sm font-medium text-slate-700">Assigned Facility</label>
                  <select
                    required
                    value={formState.facility_id || ''}
                    onChange={(e) => setFormState((p) => ({ ...p, facility_id: e.target.value }))}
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
                <label className="block text-sm font-medium text-slate-700">
                  {editingId ? 'New Password (optional)' : 'Password (min 8 chars)'}
                </label>
                <input
                  type="password"
                  required={!editingId}
                  minLength={editingId ? undefined : 8}
                  value={formState.password || ''}
                  onChange={(e) => setFormState((p) => ({ ...p, password: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </>
          )}

          {modalKind === 'facility' && (
            <>
              <div>
                <label className="block text-sm font-medium text-slate-700">Facility Name</label>
                <input
                  type="text"
                  required
                  value={formState.name || ''}
                  onChange={(e) => setFormState((p) => ({ ...p, name: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700">Type</label>
                <select
                  value={formState.type || 'clinic'}
                  onChange={(e) => setFormState((p) => ({ ...p, type: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                >
                  <option value="warehouse">Warehouse</option>
                  <option value="hospital">Hospital</option>
                  <option value="health_center">Health Center</option>
                  <option value="clinic">Clinic</option>
                </select>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Latitude</label>
                  <input
                    type="number"
                    step="any"
                    min={-90}
                    max={90}
                    required
                    value={formState.latitude ?? ''}
                    onChange={(e) => setFormState((p) => ({ ...p, latitude: e.target.value }))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">Longitude</label>
                  <input
                    type="number"
                    step="any"
                    min={-180}
                    max={180}
                    required
                    value={formState.longitude ?? ''}
                    onChange={(e) => setFormState((p) => ({ ...p, longitude: e.target.value }))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={Boolean(formState.has_cold_storage)}
                  onChange={(e) =>
                    setFormState((p) => ({ ...p, has_cold_storage: e.target.checked }))
                  }
                  className="h-4 w-4 rounded border-slate-300 text-teal-600"
                />
                Has cold storage
              </label>
            </>
          )}

          {modalKind === 'medicine' && (
            <>
              <div>
                <label className="block text-sm font-medium text-slate-700">Medicine Name</label>
                <input
                  type="text"
                  required
                  value={formState.name || ''}
                  onChange={(e) => setFormState((p) => ({ ...p, name: e.target.value }))}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Form</label>
                  <input
                    type="text"
                    required
                    value={formState.form || ''}
                    onChange={(e) => setFormState((p) => ({ ...p, form: e.target.value }))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">Unit</label>
                  <input
                    type="text"
                    required
                    value={formState.unit || ''}
                    onChange={(e) => setFormState((p) => ({ ...p, unit: e.target.value }))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Pack Size</label>
                  <input
                    type="number"
                    min={1}
                    required
                    value={formState.pack_size ?? ''}
                    onChange={(e) => setFormState((p) => ({ ...p, pack_size: e.target.value }))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Lead Time (days)
                  </label>
                  <input
                    type="number"
                    min={0}
                    required
                    value={formState.lead_time_days ?? ''}
                    onChange={(e) =>
                      setFormState((p) => ({ ...p, lead_time_days: e.target.value }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={Boolean(formState.cold_chain)}
                  onChange={(e) => setFormState((p) => ({ ...p, cold_chain: e.target.checked }))}
                  className="h-4 w-4 rounded border-slate-300 text-teal-600"
                />
                Cold-chain required
              </label>
            </>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setModalKind(null)}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
            >
              {saving ? 'Saving...' : 'Save'}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
