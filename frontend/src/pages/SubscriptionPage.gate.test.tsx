// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SubscriptionPage from '@/pages/SubscriptionPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getPortalPublishStatus: vi.fn(async () => ({ portal_ready: true, warnings: [] })),
  getSecuritySettings: vi.fn(async () => ({ portal_link_ttl_days: 30 })),
  updateSecuritySettings: vi.fn(async () => ({ portal_link_ttl_days: 30 })),
}))

const unlockCodes = vi.hoisted(() => ({
  getUnlockCodes: vi.fn(async () => []),
  revokeUnlockCode: vi.fn(),
}))

const auth = vi.hoisted(() => ({ role: 'user' }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/unlockCodes', () => unlockCodes)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/components/dashboard/UnlockCodeCreateDialog', () => ({ default: () => null }))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

afterEach(() => {
  cleanup()
  auth.role = 'user'
})

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/subscription']}>
      <Routes>
        <Route path="/subscription" element={<SubscriptionPage />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('SubscriptionPage: роль', () => {
  it('не-администратор получает редирект, а не 403 от трёх admin-запросов', async () => {
    renderPage()

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getPortalPublishStatus).not.toHaveBeenCalled()
    expect(unlockCodes.getUnlockCodes).not.toHaveBeenCalled()
  })

  it('администратор видит страницу как раньше', async () => {
    auth.role = 'admin'

    renderPage()

    expect(await screen.findByText('Клиентский портал')).toBeTruthy()
    expect(api.getPortalPublishStatus).toHaveBeenCalled()
  })
})
