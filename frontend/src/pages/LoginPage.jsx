import { useEffect, useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { getApiErrorMessage } from '../api/client'
import { fetchHealth } from '../api/services'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { StatusBadge } from '../components/ui/StatusBadge'
import { useAuth } from '../context/authState'

const DEMO_ACCOUNTS = [
  {
    label: 'District Supply Officer',
    email: 'officer@mediflow.ai',
    password: 'DemoPass123!',
    scope: 'All facilities & approvals',
  },
  {
    label: 'Facility Pharmacist',
    email: 'pharmacist@mediflow.ai',
    password: 'DemoPass123!',
    scope: 'Own facility stock & CSV upload',
  },
  {
    label: 'Admin',
    email: 'admin@mediflow.ai',
    password: 'DemoPass123!',
    scope: 'Users, facilities, medicines & settings',
  },
]

export function LoginPage() {
  const { isAuthenticated, login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const redirectTarget = location.state?.from?.pathname || '/'

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [health, setHealth] = useState(null)

  useEffect(() => {
    let active = true
    fetchHealth()
      .then((data) => {
        if (active) setHealth(data)
      })
      .catch(() => {
        if (active) setHealth({ status: 'offline' })
      })
    return () => {
      active = false
    }
  }, [])

  if (isAuthenticated) {
    return <Navigate to={redirectTarget} replace />
  }

  async function performLogin(targetEmail, targetPassword) {
    setSubmitting(true)
    setError('')
    try {
      await login(targetEmail, targetPassword)
      navigate(redirectTarget, { replace: true })
    } catch (err) {
      setError(getApiErrorMessage(err, 'Invalid email or password'))
    } finally {
      setSubmitting(false)
    }
  }

  function handleSubmit(e) {
    e.preventDefault()
    performLogin(email, password)
  }

  function handleDemoSignIn(account) {
    setEmail(account.email)
    setPassword(account.password)
    performLogin(account.email, account.password)
  }

  const dbStatus = health?.database?.status
  const healthTone =
    dbStatus === 'connected' ? 'ok' : health?.status === 'ok' ? 'watch' : 'critical'
  const healthLabel =
    dbStatus === 'connected'
      ? 'API & DB Online'
      : dbStatus === 'not_configured'
        ? 'API Online (DB not configured)'
        : health?.status === 'degraded'
          ? 'API Degraded (DB offline)'
          : health
            ? 'API Offline'
            : 'Checking API...'

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-100 p-4 sm:p-6">
      <div className="grid w-full max-w-4xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-lg md:grid-cols-5">
        {/* Left brand & demo accounts panel */}
        <section className="flex flex-col justify-between bg-slate-900 p-6 text-slate-100 sm:p-8 md:col-span-2">
          <div>
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-teal-500 text-base font-bold text-slate-950">
                M
              </div>
              <span className="text-lg font-bold tracking-tight text-white">MediFlow AI</span>
            </div>
            <h1 className="mt-6 text-xl font-bold text-white">
              Medicine Supply Intelligence Platform
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-slate-300">
              Predict stockouts early, surface expiry risk, and coordinate safe inter-facility transfers.
            </p>
          </div>

          <div className="mt-8 border-t border-slate-800 pt-5">
            <p className="text-xs font-semibold uppercase tracking-wider text-teal-400">
              Demo Accounts
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Click any role below to sign in with seeded credentials.
            </p>
            <div className="mt-3 space-y-2.5">
              {DEMO_ACCOUNTS.map((acc) => (
                <button
                  key={acc.email}
                  type="button"
                  disabled={submitting}
                  onClick={() => handleDemoSignIn(acc)}
                  className="w-full rounded-xl border border-slate-700 bg-slate-800/70 p-3 text-left transition hover:border-teal-500 hover:bg-slate-800 disabled:opacity-50"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-white">{acc.label}</span>
                    <span className="text-[11px] font-medium text-teal-400">Use →</span>
                  </div>
                  <p className="mt-0.5 truncate text-xs text-slate-300">{acc.email}</p>
                  <p className="mt-0.5 text-[11px] text-slate-400">{acc.scope}</p>
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* Right login form */}
        <section className="flex flex-col justify-center p-6 sm:p-8 md:col-span-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-xl font-bold text-slate-900">Sign in</h2>
              <p className="mt-1 text-sm text-slate-500">
                Enter your email and password to access your workspace.
              </p>
            </div>
            <StatusBadge label={healthLabel} tone={healthTone} />
          </div>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <ErrorBanner message={error} />

            <div>
              <label htmlFor="login-email" className="block text-sm font-medium text-slate-700">
                Email address
              </label>
              <input
                id="login-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="officer@mediflow.ai"
                className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm text-slate-900 shadow-xs focus:border-teal-600 focus:ring-2 focus:ring-teal-600/20 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="login-password" className="block text-sm font-medium text-slate-700">
                Password
              </label>
              <input
                id="login-password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm text-slate-900 shadow-xs focus:border-teal-600 focus:ring-2 focus:ring-teal-600/20 focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-xl bg-teal-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? 'Signing in...' : 'Sign in'}
            </button>
          </form>

          <p className="mt-6 text-xs text-slate-500">
            Demo password: <code className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">DemoPass123!</code>
          </p>
        </section>
      </div>
    </main>
  )
}
