import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { ProtectedRoute } from './components/ProtectedRoute'
import { AuthProvider } from './context/AuthContext'
import { AdminPage } from './pages/AdminPage'
import { DashboardPage } from './pages/DashboardPage'
import { DataSettingsPage } from './pages/DataSettingsPage'
import { InventoryPage } from './pages/InventoryPage'
import { LoginPage } from './pages/LoginPage'
import { MapPage } from './pages/MapPage'
import { MedicineDetailPage } from './pages/MedicineDetailPage'
import { ProcurementPage } from './pages/ProcurementPage'
import { TransfersPage } from './pages/TransfersPage'

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />

          <Route
            element={
              <ProtectedRoute>
                <Layout />
              </ProtectedRoute>
            }
          >
            <Route path="/" element={<DashboardPage />} />
            <Route path="/inventory" element={<InventoryPage />} />
            <Route path="/transfers" element={<TransfersPage />} />
            <Route path="/map" element={<MapPage />} />
            <Route
              path="/procurement"
              element={
                <ProtectedRoute allowedRoles={['district_officer', 'admin']}>
                  <ProcurementPage />
                </ProtectedRoute>
              }
            />
            <Route path="/medicines/:facilityId/:medicineId" element={<MedicineDetailPage />} />
            <Route
              path="/data-settings"
              element={
                <ProtectedRoute allowedRoles={['pharmacist', 'admin']}>
                  <DataSettingsPage />
                </ProtectedRoute>
              }
            />
            <Route
              path="/admin"
              element={
                <ProtectedRoute allowedRoles={['admin']}>
                  <AdminPage />
                </ProtectedRoute>
              }
            />
          </Route>

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}

export default App
