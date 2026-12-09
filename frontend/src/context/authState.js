import { createContext, useContext } from 'react'

export const AuthContext = createContext(null)

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return ctx
}

export const ROLE_LABELS = {
  district_officer: 'District Supply Officer',
  pharmacist: 'Facility Pharmacist',
  admin: 'Admin',
}
