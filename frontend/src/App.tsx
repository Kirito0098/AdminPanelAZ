import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { routerBasename } from './lib/panelBase'
import LazyPage from './components/LazyPage'
import ProtectedRoute from './components/ProtectedRoute'
import { AuthProvider } from './context/AuthContext'
import { NotificationProvider } from './context/NotificationContext'
import { lazyWithRetry } from './lib/lazyWithRetry'
import LoginPage from './pages/LoginPage'

// The entry bundle must stay neutral for anonymous visitors (see scripts/check-entry-chunks.mjs):
// panel pages, layout and their providers live in AppShell, loaded only after login.
const AppShell = lazyWithRetry(() => import('./AppShell'))
const PortalPage = lazyWithRetry(() => import('./pages/PortalPage'))

// A single data router owns browser history so AppShell can block POP transitions.
const router = createBrowserRouter(
  [
    { path: '/login', element: <LoginPage /> },
    {
      path: '/p/:token',
      element: (
        <LazyPage>
          <PortalPage />
        </LazyPage>
      ),
    },
    {
      path: '*',
      element: (
        <ProtectedRoute>
          <LazyPage>
            <AppShell />
          </LazyPage>
        </ProtectedRoute>
      ),
    },
  ],
  { basename: routerBasename },
)

export default function App() {
  return (
    <AuthProvider>
      <NotificationProvider>
        <RouterProvider router={router} />
      </NotificationProvider>
    </AuthProvider>
  )
}
