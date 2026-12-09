import { useCallback, useEffect, useMemo, useState } from 'react'
import { TOKEN_STORAGE_KEY } from '../api/client'
import { fetchCurrentUser, loginRequest } from '../api/services'
import { AuthContext } from './authState'

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_STORAGE_KEY))
  const [initializing, setInitializing] = useState(() => Boolean(localStorage.getItem(TOKEN_STORAGE_KEY)))

  const clearSession = useCallback(() => {
    localStorage.removeItem(TOKEN_STORAGE_KEY)
    setToken(null)
    setUser(null)
  }, [])

  useEffect(() => {
    let active = true

    async function hydrate() {
      if (!token) {
        if (active) {
          setUser(null)
          setInitializing(false)
        }
        return
      }

      try {
        const me = await fetchCurrentUser()
        if (active) {
          setUser(me)
        }
      } catch {
        if (active) {
          clearSession()
        }
      } finally {
        if (active) {
          setInitializing(false)
        }
      }
    }

    hydrate()
    return () => {
      active = false
    }
  }, [token, clearSession])

  useEffect(() => {
    function handleUnauthorized() {
      clearSession()
    }
    window.addEventListener('mediflow:unauthorized', handleUnauthorized)
    return () => {
      window.removeEventListener('mediflow:unauthorized', handleUnauthorized)
    }
  }, [clearSession])

  const login = useCallback(async (email, password) => {
    const data = await loginRequest(email, password)
    localStorage.setItem(TOKEN_STORAGE_KEY, data.access_token)
    setToken(data.access_token)
    setUser(data.user)
    return data.user
  }, [])

  const value = useMemo(
    () => ({
      user,
      token,
      initializing,
      isAuthenticated: Boolean(user && token),
      login,
      logout: clearSession,
    }),
    [user, token, initializing, login, clearSession],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
