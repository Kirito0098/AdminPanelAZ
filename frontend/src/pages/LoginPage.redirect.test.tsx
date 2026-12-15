// @vitest-environment jsdom
import { cleanup, render, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LoginPage from '@/pages/LoginPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 400) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getCaptchaRequired: vi.fn(async () => ({ required: false })),
  getFeatureModules: vi.fn(async () => ({ features: {} })),
  getPasskeyLoginOptions: vi.fn(),
  getTelegramLoginConfig: vi.fn(async () => null),
  login2FA: vi.fn(),
  loginWithCaptcha: vi.fn(),
  verifyPasskeyLogin: vi.fn(),
}))

const auth = vi.hoisted(() => ({
  user: null,
  login: vi.fn(),
  loading: false,
  setToken: vi.fn(async () => undefined),
  unavailable: null,
  retry: vi.fn(),
  sessionEnded: false,
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/lib/passkeys', () => ({ authenticatePasskey: vi.fn() }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => auth }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

beforeEach(() => {
  window.sessionStorage.clear()
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/')
})

function renderPage() {
  return render(
    <MemoryRouter>
      <LoginPage />
    </MemoryRouter>,
  )
}

describe('LoginPage: redirect token hash', () => {
  it('clears the hash even when session comes before token', async () => {
    window.history.replaceState(null, '', '/login#session=sess-1&token=tok-1')

    renderPage()

    await waitFor(() => expect(auth.setToken).toHaveBeenCalledWith('tok-1'))
    expect(window.location.hash).toBe('')
    expect(window.sessionStorage.getItem('web_session_id')).toBe('sess-1')
  })

  it('clears a token-only hash', async () => {
    window.history.replaceState(null, '', '/login#token=tok-2')

    renderPage()

    await waitFor(() => expect(auth.setToken).toHaveBeenCalledWith('tok-2'))
    expect(window.location.hash).toBe('')
  })
})
