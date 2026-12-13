// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LoginPage from '@/pages/LoginPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    code?: string
    constructor(message: string, status = 400) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getCaptchaRequired: vi.fn(async () => ({ required: true })),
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
  setToken: vi.fn(),
  unavailable: null,
  retry: vi.fn(),
  sessionEnded: false,
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/lib/passkeys', () => ({ authenticatePasskey: vi.fn() }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => auth }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const createObjectURL = vi.fn(() => 'blob:mock')
const revokeObjectURL = vi.fn()

beforeEach(() => {
  Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true, writable: true })
  Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true, writable: true })
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: false,
      status: 502,
      headers: new Headers({ 'content-type': 'text/html' }),
      blob: async () => new Blob(['bad gateway']),
    })),
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function renderPage() {
  return render(
    <MemoryRouter>
      <LoginPage />
    </MemoryRouter>,
  )
}

describe('LoginPage: загрузка капчи', () => {
  it('502 от nginx даёт русский тост, а тело ошибки не превращается в картинку', async () => {
    renderPage()

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    expect(String(notif.error.mock.calls[0]?.[0])).toMatch(/капч/i)
    expect(createObjectURL).not.toHaveBeenCalled()
  })

  it('без полученной капчи форма не отправляется вслепую', async () => {
    const { container } = renderPage()
    await waitFor(() => expect(notif.error).toHaveBeenCalled())

    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'admin' } })
    fireEvent.change(screen.getByLabelText('Пароль'), { target: { value: 'secret' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)

    await waitFor(() => expect(notif.error).toHaveBeenCalledTimes(2))
    expect(String(notif.error.mock.calls[1]?.[0])).toMatch(/капч/i)
    expect(auth.login).not.toHaveBeenCalled()
    expect(api.loginWithCaptcha).not.toHaveBeenCalled()
  })
})
