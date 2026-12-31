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
  getCaptchaRequired: vi.fn<() => Promise<{ required: boolean }>>(),
  getFeatureModules: vi.fn(async () => ({ features: {} })),
  getPasskeyLoginOptions: vi.fn(),
  getTelegramLoginConfig: vi.fn(),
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
  window.sessionStorage.clear()
  window.history.replaceState(null, '', '/')
  api.getCaptchaRequired.mockReset().mockResolvedValue({ required: false })
  api.getFeatureModules.mockReset().mockResolvedValue({ features: {} })
  api.getPasskeyLoginOptions.mockReset()
  api.getTelegramLoginConfig.mockReset().mockResolvedValue(null)
  api.login2FA.mockReset()
  api.loginWithCaptcha.mockReset()
  api.verifyPasskeyLogin.mockReset()
  auth.login.mockReset()
  auth.setToken.mockReset().mockResolvedValue(undefined)
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  createObjectURL.mockClear()
  revokeObjectURL.mockClear()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.sessionStorage.clear()
  window.history.replaceState(null, '', '/')
})

function renderPage() {
  return render(
    <MemoryRouter>
      <LoginPage />
    </MemoryRouter>,
  )
}

function renderAndSubmit() {
  const { container } = renderPage()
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
    expect(screen.queryByLabelText('Код из приложения или резервный')).toBeNull()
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

    await waitFor(() => expect(screen.queryByRole('button', { name: /^Войти$/ })).toBeNull())
    expect(screen.queryByLabelText('Код из приложения или резервный')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Войти с passkey' })).toBeNull()
  })

  it('оставляет поле TOTP, когда TOTP доступен', async () => {
    auth.login.mockResolvedValue({
      requires_2fa: true,
      temp_token: 'tmp',
      passkey_available: false,
      totp_available: true,
    })
    renderAndSubmit()

    expect(await screen.findByLabelText('Код из приложения или резервный')).toBeTruthy()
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

  it.each([
    {
      name: 'возвращает к вводу пароля, когда сессия 2FA истекла',
      message: 'Сессия 2FA истекла, войдите снова',
      stays: false,
    },
    {
      name: 'остаётся на шаге 2FA при неверном коде',
      message: 'Неверный код 2FA',
      stays: true,
    },
  ])('$name', async ({ message, stays }) => {
    auth.login.mockResolvedValue(totpChallenge)
    api.login2FA.mockRejectedValue(new api.ApiError(message, 401))
    const container = renderAndSubmit()

    fireEvent.change(await screen.findByLabelText('Код из приложения или резервный'), { target: { value: '123456' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)

    if (stays) {
      expect(await screen.findByText(message)).toBeTruthy()
      expect(screen.getByLabelText('Код из приложения или резервный')).toBeTruthy()
    } else {
      await waitFor(() => expect(notif.error).toHaveBeenCalledWith(message))
      await waitFor(() => expect(screen.queryByLabelText('Код из приложения или резервный')).toBeNull())
    }
  })

  it('не требует логин и пароль на шаге 2FA', async () => {
    auth.login.mockResolvedValue(totpChallenge)
    const container = renderAndSubmit()

    const code = await screen.findByLabelText('Код из приложения или резервный')
    expect(container.querySelector('[autocomplete="current-password"]')).toBeNull()
    fireEvent.change(code, { target: { value: '123456' } })
    const form = container.querySelector('form') as HTMLFormElement
    expect(form.checkValidity()).toBe(true)
    api.login2FA.mockResolvedValue({ access_token: 'verified' })
    fireEvent.submit(form)
    await waitFor(() => expect(auth.setToken).toHaveBeenCalledWith('verified'))
    expect(api.login2FA).toHaveBeenCalledWith('tmp', '123456')
    expect(auth.login).toHaveBeenCalledTimes(1)
  })
})

describe('LoginPage: загрузка капчи', () => {
  beforeEach(() => {
    api.getCaptchaRequired.mockResolvedValue({ required: true })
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

  it('502 от nginx даёт ошибку, а тело ошибки не превращается в картинку', async () => {
    renderPage()

    await waitFor(() => expect(notif.error).toHaveBeenCalledTimes(1))
    expect(String(notif.error.mock.calls[0]?.[0]).length).toBeGreaterThan(0)
    expect(createObjectURL).not.toHaveBeenCalled()
  })

  it('без полученной капчи форма не отправляется вслепую', async () => {
    const { container } = renderPage()
    await waitFor(() => expect(notif.error).toHaveBeenCalledTimes(1))

    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'admin' } })
    fireEvent.change(screen.getByLabelText('Пароль'), { target: { value: 'secret' } })
    fireEvent.submit(container.querySelector('form') as HTMLFormElement)

    await waitFor(() => expect(notif.error).toHaveBeenCalledTimes(2))
    expect(String(notif.error.mock.calls[1]?.[0]).length).toBeGreaterThan(0)
    expect(auth.login).not.toHaveBeenCalled()
    expect(api.loginWithCaptcha).not.toHaveBeenCalled()
  })
})

describe('LoginPage: redirect token hash', () => {
  it.each([
    {
      name: 'clears the hash even when session comes before token',
      hash: '/login#session=sess-1&token=tok-1',
      token: 'tok-1',
      sessionId: 'sess-1',
    },
    {
      name: 'clears a token-only hash',
      hash: '/login#token=tok-2',
      token: 'tok-2',
      sessionId: null,
    },
  ])('$name', async ({ hash, token, sessionId }) => {
    window.history.replaceState(null, '', hash)

    renderPage()

    await waitFor(() => expect(auth.setToken).toHaveBeenCalledWith(token))
    expect(window.location.hash).toBe('')
    expect(window.sessionStorage.getItem('web_session_id')).toBe(sessionId)
  })
})
