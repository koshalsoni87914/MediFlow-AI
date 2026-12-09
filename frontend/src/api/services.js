import { apiClient } from './client'

export async function fetchHealth() {
  const { data } = await apiClient.get('/health')
  return data
}

export async function loginRequest(email, password) {
  const { data } = await apiClient.post('/auth/login', { email, password })
  return data
}

export async function fetchCurrentUser() {
  const { data } = await apiClient.get('/auth/me')
  return data
}

export async function fetchFacilities(params = {}) {
  const { data } = await apiClient.get('/facilities', { params })
  return data
}

export async function fetchMedicines(params = {}) {
  const { data } = await apiClient.get('/medicines', { params })
  return data
}

export async function fetchInventory(params = {}) {
  const { data } = await apiClient.get('/inventory', { params })
  return data
}

export async function createBatch(payload) {
  const { data } = await apiClient.post('/inventory', payload)
  return data
}

export async function updateBatchStock(batchId, payload) {
  const { data } = await apiClient.patch(`/inventory/${batchId}`, payload)
  return data
}

export async function uploadInventoryCsv(file) {
  const formData = new FormData()
  formData.append('file', file)
  const { data } = await apiClient.post('/inventory/upload', formData)
  return data
}

export async function uploadConsumptionCsv(file) {
  const formData = new FormData()
  formData.append('file', file)
  const { data } = await apiClient.post('/consumption/upload', formData)
  return data
}

export async function fetchAdminUsers(params = {}) {
  const { data } = await apiClient.get('/admin/users', { params })
  return data
}

export async function createAdminUser(payload) {
  const { data } = await apiClient.post('/admin/users', payload)
  return data
}

export async function updateAdminUser(userId, payload) {
  const { data } = await apiClient.patch(`/admin/users/${userId}`, payload)
  return data
}

export async function deleteAdminUser(userId) {
  await apiClient.delete(`/admin/users/${userId}`)
}

export async function createAdminFacility(payload) {
  const { data } = await apiClient.post('/admin/facilities', payload)
  return data
}

export async function updateAdminFacility(facilityId, payload) {
  const { data } = await apiClient.patch(`/admin/facilities/${facilityId}`, payload)
  return data
}

export async function deleteAdminFacility(facilityId) {
  await apiClient.delete(`/admin/facilities/${facilityId}`)
}

export async function createAdminMedicine(payload) {
  const { data } = await apiClient.post('/admin/medicines', payload)
  return data
}

export async function updateAdminMedicine(medicineId, payload) {
  const { data } = await apiClient.patch(`/admin/medicines/${medicineId}`, payload)
  return data
}

export async function deleteAdminMedicine(medicineId) {
  await apiClient.delete(`/admin/medicines/${medicineId}`)
}

export async function fetchAdminSettings() {
  const { data } = await apiClient.get('/admin/settings')
  return data
}

export async function updateAdminSettings(payload) {
  const { data } = await apiClient.put('/admin/settings', payload)
  return data
}

export async function fetchDashboard() {
  const { data } = await apiClient.get('/dashboard')
  return data
}

export async function runAnalysis() {
  const { data } = await apiClient.post('/analysis/run', null, { timeout: 60000 })
  return data
}

export async function fetchRisks(params = {}) {
  const { data } = await apiClient.get('/risks', { params })
  return data
}

export async function fetchForecastDetail(facilityId, medicineId) {
  const { data } = await apiClient.get(`/forecasts/${facilityId}/${medicineId}`)
  return data
}

export async function fetchTransfers(params = {}) {
  const { data } = await apiClient.get('/transfers', { params })
  return data
}

export async function performTransferAction(transferId, action, note = null) {
  const payload = note ? { note } : {}
  const { data } = await apiClient.post(`/transfers/${transferId}/${action}`, payload)
  return data
}

export async function fetchProcurement(params = {}) {
  const { data } = await apiClient.get('/procurement', { params })
  return data
}

export async function exportProcurementCsv(params = {}) {
  const response = await apiClient.get('/procurement/export', {
    params,
    responseType: 'blob',
  })
  return response.data
}
