import { useCallback, useEffect, useState } from 'react'
import { getApiErrorMessage } from '../api/client'
import {
  fetchAdminSettings,
  updateAdminSettings,
  uploadConsumptionCsv,
  uploadInventoryCsv,
} from '../api/services'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { LoadingState } from '../components/ui/LoadingState'
import { StatusBadge } from '../components/ui/StatusBadge'
import { useAuth } from '../context/authState'

function CsvUploadCard({ title, description, expectedColumns, onUpload }) {
  const [file, setFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)

  async function handleSubmit(e) {
    e.preventDefault()
    if (!file) {
      setError('Please select a CSV file first')
      return
    }
    setUploading(true)
    setError('')
    setResult(null)
    try {
      const res = await onUpload(file)
      setResult(res)
    } catch (err) {
      setError(getApiErrorMessage(err, 'CSV upload failed'))
    } finally {
      setUploading(false)
    }
  }

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      <p className="mt-1 text-sm text-slate-600">{description}</p>
      <p className="mt-2 text-xs text-slate-500">
        Required columns:{' '}
        <code className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">{expectedColumns}</code>
      </p>

      <form onSubmit={handleSubmit} className="mt-4 space-y-3">
        <ErrorBanner message={error} />

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <input
            type="file"
            accept=".csv,text/csv"
            onChange={(e) => {
              setFile(e.target.files?.[0] || null)
              setResult(null)
              setError('')
            }}
            className="block w-full text-sm text-slate-600 file:mr-3 file:rounded-lg file:border file:border-slate-300 file:bg-slate-50 file:px-3 file:py-2 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-100"
          />
          <button
            type="submit"
            disabled={uploading || !file}
            className="shrink-0 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-55"
          >
            {uploading ? 'Uploading...' : 'Upload CSV'}
          </button>
        </div>
      </form>

      {result && (
        <div className="mt-4 space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-700">
              Upload Result
            </span>
            <StatusBadge
              label={result.errors.length === 0 ? 'All rows valid' : `${result.errors.length} row error(s)`}
              tone={result.errors.length === 0 ? 'ok' : 'high'}
            />
          </div>

          <div className="grid grid-cols-2 gap-2 text-center text-xs sm:grid-cols-4">
            <div className="rounded-lg bg-white p-2 border border-slate-200">
              <p className="text-slate-500">Total Rows</p>
              <p className="font-bold text-slate-900">{result.total_rows}</p>
            </div>
            <div className="rounded-lg bg-white p-2 border border-slate-200">
              <p className="text-slate-500">Inserted</p>
              <p className="font-bold text-emerald-700">{result.inserted}</p>
            </div>
            <div className="rounded-lg bg-white p-2 border border-slate-200">
              <p className="text-slate-500">Updated</p>
              <p className="font-bold text-teal-700">{result.updated}</p>
            </div>
            <div className="rounded-lg bg-white p-2 border border-slate-200">
              <p className="text-slate-500">Skipped</p>
              <p className="font-bold text-rose-700">{result.skipped}</p>
            </div>
          </div>

          {result.errors.length > 0 && (
            <div className="overflow-x-auto rounded-lg border border-rose-200 bg-white">
              <table className="min-w-full divide-y divide-rose-100 text-left text-xs">
                <thead className="bg-rose-50 font-semibold text-rose-800">
                  <tr>
                    <th className="px-3 py-2">Row</th>
                    <th className="px-3 py-2">Field</th>
                    <th className="px-3 py-2">Value</th>
                    <th className="px-3 py-2">Error</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-rose-100 text-slate-700">
                  {result.errors.map((errItem, idx) => (
                    <tr key={`${errItem.row}-${idx}`}>
                      <td className="px-3 py-2 font-mono font-semibold">{errItem.row}</td>
                      <td className="px-3 py-2 font-mono">{errItem.field || '—'}</td>
                      <td className="px-3 py-2 font-mono text-slate-500">{errItem.value || '—'}</td>
                      <td className="px-3 py-2 text-rose-700">{errItem.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

export function DataSettingsPage() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'

  const [settingsForm, setSettingsForm] = useState(null)
  const [settingsTick, setSettingsTick] = useState(0)
  const [settingsLoading, setSettingsLoading] = useState(isAdmin)
  const [settingsSaving, setSettingsSaving] = useState(false)
  const [settingsError, setSettingsError] = useState('')
  const [settingsSuccess, setSettingsSuccess] = useState('')

  const reloadSettings = useCallback(() => {
    if (!isAdmin) return
    setSettingsLoading(true)
    setSettingsError('')
    setSettingsTick((t) => t + 1)
  }, [isAdmin])

  useEffect(() => {
    if (!isAdmin) return undefined
    let active = true

    fetchAdminSettings()
      .then((data) => {
        if (active) {
          setSettingsForm(data)
          setSettingsError('')
        }
      })
      .catch((err) => {
        if (active) {
          setSettingsError(getApiErrorMessage(err, 'Failed to load threshold settings'))
        }
      })
      .finally(() => {
        if (active) setSettingsLoading(false)
      })

    return () => {
      active = false
    }
  }, [isAdmin, settingsTick])

  async function handleSaveSettings(e) {
    e.preventDefault()
    if (!settingsForm) return
    setSettingsSaving(true)
    setSettingsError('')
    setSettingsSuccess('')
    try {
      const updated = await updateAdminSettings({
        safety_days: Number(settingsForm.safety_days),
        max_distance_km: Number(settingsForm.max_distance_km),
        min_shelf_life_days: Number(settingsForm.min_shelf_life_days),
        review_days: Number(settingsForm.review_days),
        donor_surplus_horizon_days: Number(settingsForm.donor_surplus_horizon_days),
        critical_days: Number(settingsForm.critical_days),
        watch_buffer_days: Number(settingsForm.watch_buffer_days),
      })
      setSettingsForm(updated)
      setSettingsSuccess('Threshold settings saved successfully.')
    } catch (err) {
      setSettingsError(getApiErrorMessage(err, 'Failed to save settings'))
    } finally {
      setSettingsSaving(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Data & Settings</h1>
        <p className="mt-1 text-sm text-slate-600">
          Import batch stock or daily consumption CSVs with idempotent upserts
          {isAdmin ? ' and configure analysis thresholds.' : '.'}
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <CsvUploadCard
          title="Upload Inventory CSV"
          description="Upserts stock batches by facility, medicine, and batch number. Re-uploading the same file will not create duplicates."
          expectedColumns="facility, medicine, batch_no, quantity, expiry_date"
          onUpload={uploadInventoryCsv}
        />

        <CsvUploadCard
          title="Upload Consumption CSV"
          description="Upserts daily dispensing records by facility, medicine, and date. Re-uploading the same file will not create duplicates."
          expectedColumns="facility, medicine, date, quantity, stocked_out"
          onUpload={uploadConsumptionCsv}
        />
      </div>

      {isAdmin && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Analysis Thresholds</h2>
              <p className="mt-1 text-sm text-slate-600">
                Configurable parameters used for risk classification, redistribution, and procurement.
              </p>
            </div>
            <StatusBadge label="Admin Only" tone="info" />
          </div>

          <div className="mt-4 space-y-4">
            <ErrorBanner message={settingsError} onRetry={reloadSettings} />
            {settingsSuccess && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
                {settingsSuccess}
              </div>
            )}

            {settingsLoading ? (
              <LoadingState message="Loading settings..." />
            ) : (
              settingsForm && (
                <form onSubmit={handleSaveSettings} className="space-y-4">
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    {[
                      { key: 'safety_days', label: 'Safety Days', step: 1, min: 0 },
                      { key: 'max_distance_km', label: 'Max Transfer Distance (km)', step: 0.5, min: 1 },
                      { key: 'min_shelf_life_days', label: 'Min Shelf Life on Arrival (d)', step: 1, min: 0 },
                      { key: 'review_days', label: 'Procurement Review Days', step: 1, min: 0 },
                      { key: 'donor_surplus_horizon_days', label: 'Donor Surplus Horizon (d)', step: 1, min: 1 },
                      { key: 'critical_days', label: 'Critical Stockout Window (d)', step: 1, min: 0 },
                      { key: 'watch_buffer_days', label: 'Watch Buffer Days', step: 1, min: 0 },
                    ].map((field) => (
                      <div key={field.key}>
                        <label
                          htmlFor={`setting-${field.key}`}
                          className="block text-xs font-medium text-slate-700"
                        >
                          {field.label}
                        </label>
                        <input
                          id={`setting-${field.key}`}
                          type="number"
                          min={field.min}
                          step={field.step}
                          required
                          value={settingsForm[field.key]}
                          onChange={(e) => {
                            setSettingsSuccess('')
                            setSettingsForm((prev) => ({
                              ...prev,
                              [field.key]: e.target.value,
                            }))
                          }}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                        />
                      </div>
                    ))}
                  </div>

                  <div className="flex justify-end">
                    <button
                      type="submit"
                      disabled={settingsSaving}
                      className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
                    >
                      {settingsSaving ? 'Saving...' : 'Save Thresholds'}
                    </button>
                  </div>
                </form>
              )
            )}
          </div>
        </section>
      )}
    </div>
  )
}
