import { Link, Navigate, useLocation } from 'react-router-dom'
import { ROLE_LABELS, useAuth } from '../context/authState'
import { LoadingState } from './ui/LoadingState'

export function ProtectedRoute({ allowedRoles, children }) {
  const { user, initializing, isAuthenticated } = useAuth()
  const location = useLocation()

  if (initializing) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-sm">
          <LoadingState message="Verifying your session..." />
        </div>
      </div>
    )
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace state={{ from: location }} />
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return (
      <div className="mx-auto max-w-lg rounded-2xl border border-rose-200 bg-white p-8 text-center shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wider text-rose-600">403 Forbidden</p>
        <h1 className="mt-2 text-xl font-bold text-slate-900">Access Restricted</h1>
        <p className="mt-2 text-sm text-slate-600">
          Your role ({ROLE_LABELS[user.role] || user.role}) does not have permission to view this page.
        </p>
        <Link
          to="/inventory"
          className="mt-5 inline-flex items-center rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700"
        >
          Go to Inventory
        </Link>
      </div>
    )
  }

  return children
}
