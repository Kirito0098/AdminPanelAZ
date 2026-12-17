// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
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

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

function renderAndSubmit() {
  const { container } = render(
    <MemoryRouter>
      <LoginPage />
    </MemoryRouter>,
  )
  fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'alice' } })
  fireEvent.change(screen.getByLabelText('Пароль'), { target: { value: 'secret' } })
  fireEvent.submit(container.querySelector('form') as HTMLFormElement)
  return container
}

describe('LoginPage: поле 2FA по доступному фактору', () => {
  it('не показывает поле TOTP, если доступен только passkey', async () => {
    auth.login.mockResolvedValue({
      requires_2fa: true,
      temp_token: 'tmp',
      passkey_available: true,
      totp_available: false,
    })
    renderAndSubmit()

    expect(await screen.findByRole('button', { name: 'Войти с passkey' })).toBeTruthy()
    expect(screen.queryByLabelText('Код 2FA')).toBeNull()
    expect(screen.queryByRole('button', { name: /^Войти$/ })).toBeNull()
  })

  it('объясняет ситуацию, если не настроены ни TOTP, ни passkey', async () => {
    auth.login.mockResolvedValue({
      requires_2fa: true,
      temp_token: 'tmp',
      passkey_available: false,
      totp_available: false,
    })
    renderAndSubmit()

    await waitFor(() => expect(screen.getByText(/ни TOTP, ни passkey/i)).toBeTruthy())
    expect(screen.queryByLabelText('Код 2FA')).toBeNull()
  })

  it('оставляет поле TOTP, когда TOTP доступен', async () => {
    auth.login.mockResolvedValue({
      requires_2fa: true,
      temp_token: 'tmp',
      passkey_available: false,
      totp_available: true,
    })
    renderAndSubmit()

    expect(await screen.findByLabelText('Код 2FA')).toBeTruthy()
    expect(screen.getByRole('button', { name: /^Войти$/ })).toBeTruthy()
  })
})


describe('LoginPage: шаг 2FA и истёкший временный токен', () => {
  const totpChallenge = {
    requires_2fa: true,
    temp_token: 'tmp',
    passkey_available: false,
    totp_available: true,
  }

  it('возвращает к вводу пароля, когда сессия 2FA истекла', async () => {
    auth.login.mockResolvedValue(totpChallenge)
    api.login2FA.mockRejectedValue(new api.ApiError('Сессия 2FA истекла, войдите снова', 401))
    const container = renderAndSubmit()

    fireEvent.change(await screen.findByLabelText('Код 2FA'), { target: { value: '123456' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)

    await waitFor(() => expect(screen.queryByLabelText('Код 2FA')).toBeNull())
    expect(notif.error).toHaveBeenCalledWith('Сессия 2FA истекла, войдите снова')
  })

  it('остаётся на шаге 2FA при неверном коде', async () => {
    auth.login.mockResolvedValue(totpChallenge)
    api.login2FA.mockRejectedValue(new api.ApiError('Неверный код 2FA', 401))
    const container = renderAndSubmit()

    fireEvent.change(await screen.findByLabelText('Код 2FA'), { target: { value: '000000' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Неверный код 2FA'))
    expect(screen.getByLabelText('Код 2FA')).toBeTruthy()
  })

  it('не требует логин и пароль на шаге 2FA', async () => {
    auth.login.mockResolvedValue(totpChallenge)
    renderAndSubmit()

    await screen.findByLabelText('Код 2FA')
    expect(screen.getByLabelText('Логин').hasAttribute('required')).toBe(false)
    expect(screen.getByLabelText('Пароль').hasAttribute('required')).toBe(false)
  })
})
