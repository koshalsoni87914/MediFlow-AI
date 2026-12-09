import { useEffect, useState } from 'react'
import axios from 'axios'

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000'

function App() {
  const [health, setHealth] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let active = true

    async function fetchHealth() {
      try {
        const response = await axios.get(`${API_URL}/health`)
        if (active) {
          setHealth(response.data)
          setError('')
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : 'Failed to reach backend')
          setHealth(null)
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    fetchHealth()
    return () => {
      active = false
    }
  }, [])

  return (
    <main className="min-h-screen bg-slate-50 text-slate-900 flex items-center justify-center p-6">
      <section className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
        <div className="flex items-center justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-teal-600">
              Environment Setup
            </p>
            <h1 className="mt-1 text-2xl font-bold text-slate-900">MediFlow AI</h1>
          </div>
          <span
            className={`inline-flex items-center rounded-full px-3 py-1 text-xs font-medium ${
              loading
                ? 'bg-slate-100 text-slate-600'
                : health?.status === 'ok'
                  ? 'bg-emerald-100 text-emerald-800'
                  : 'bg-rose-100 text-rose-800'
            }`}
          >
            {loading ? 'Checking...' : health?.status === 'ok' ? 'API Online' : 'API Offline'}
          </span>
        </div>

        <p className="mt-3 text-sm text-slate-600">
          Medicine Supply Intelligence Platform placeholder home page.
        </p>

        <div className="mt-6 rounded-xl bg-slate-900 p-4 text-sm text-slate-100">
          <div className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">
            GET {API_URL}/health
          </div>
          {loading && <p className="text-slate-300">Loading backend health status...</p>}
          {!loading && error && <p className="text-rose-400">Error: {error}</p>}
          {!loading && health && (
            <pre className="overflow-x-auto font-mono text-xs text-emerald-300">
              {JSON.stringify(health, null, 2)}
            </pre>
          )}
        </div>
      </section>
    </main>
  )
}

export default App
