import axios from 'axios'

export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000'
export const TOKEN_STORAGE_KEY = 'mediflow_access_token'

export const apiClient = axios.create({
  baseURL: API_URL,
  timeout: 15000,
})

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_STORAGE_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error?.response?.status === 401) {
      const requestUrl = error?.config?.url || ''
      if (!requestUrl.includes('/auth/login')) {
        localStorage.removeItem(TOKEN_STORAGE_KEY)
        window.dispatchEvent(new CustomEvent('mediflow:unauthorized'))
      }
    }
    return Promise.reject(error)
  },
)

export function getApiErrorMessage(error, fallback = 'An unexpected error occurred') {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => {
        const loc = Array.isArray(item?.loc) ? item.loc[item.loc.length - 1] : null
        return loc ? `${loc}: ${item.msg}` : item?.msg || JSON.stringify(item)
      })
      .join('; ')
  }
  if (typeof error?.message === 'string' && error.message.trim()) {
    return error.message
  }
  return fallback
}
