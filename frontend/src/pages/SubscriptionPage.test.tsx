// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
const features = vi.hoisted(() => ({ clientPortal: true }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/unlockCodes', () => unlockCodes)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isSettingsTabEnabled: () => true,
    isEnabled: (key: string) => (key === 'client_portal' ? features.clientPortal : true),
  }),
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
  features.clientPortal = true
  api.getPortalPublishStatus.mockReset()
  api.getPortalPublishStatus.mockResolvedValue({ portal_ready: true, warnings: [] })
  api.getSecuritySettings.mockReset()
  api.getSecuritySettings.mockResolvedValue({ portal_link_ttl_days: 30 })
  api.updateSecuritySettings.mockClear()
  notif.success.mockClear()
  notif.error.mockClear()
  notif.warning.mockClear()
})

function pageTree() {
  return (
    <MemoryRouter initialEntries={['/subscription']}>
      <Routes>
        <Route path="/subscription" element={<SubscriptionPage />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>
  )
}

function renderPage() {
  return render(pageTree())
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

describe('SubscriptionPage: срок жизни ссылки портала', () => {
  it('сохраняет бессрочный доступ только при явном нуле, не при очистке поля', async () => {
    auth.role = 'admin'
    api.updateSecuritySettings.mockResolvedValueOnce({ portal_link_ttl_days: 0 })
    renderPage()
    const field = await screen.findByRole('spinbutton')
    const save = screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement
    await waitFor(() => expect((field as HTMLInputElement).value).toBe('30'))
    for (const value of ['30', '', '-1', '1.5', '3651']) {
      fireEvent.change(field, { target: { value } })
      expect(save.disabled).toBe(true)
      fireEvent.submit(field.closest('form')!)
    }
    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    fireEvent.change(field, { target: { value: '0' } })
    fireEvent.click(save)
    await waitFor(() => expect(api.updateSecuritySettings).toHaveBeenCalledWith({ portal_link_ttl_days: 0 }))
    await waitFor(() => expect(save.disabled).toBe(true))
  })

  it('ошибка загрузки настроек не даёт сохранить значение по умолчанию', async () => {
    auth.role = 'admin'
    api.getSecuritySettings.mockRejectedValueOnce(new api.ApiError('Нет доступа к настройкам', 500))

    renderPage()

    expect(await screen.findByText('Клиентский портал')).toBeTruthy()
    const input = (await screen.findByLabelText(/Срок жизни ссылки/)) as HTMLInputElement
    await waitFor(() => expect(input.disabled).toBe(true))
    const save = screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    fireEvent.click(save)
    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    await waitFor(() => expect(notif.error).toHaveBeenCalled())
  })

  it('устаревший ответ статуса портала не показывает ошибку после смены режима', async () => {
    auth.role = 'admin'
    let rejectStatus!: (err: unknown) => void
    api.getPortalPublishStatus.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectStatus = reject
        }),
    )

    const view = renderPage()
    await waitFor(() => expect(api.getPortalPublishStatus).toHaveBeenCalled())

    features.clientPortal = false
    view.rerender(pageTree())
    rejectStatus(new api.ApiError('Поздняя ошибка', 500))
    await act(async () => {
      await Promise.resolve()
    })

    expect(notif.error).not.toHaveBeenCalled()
  })

  it('устаревший ответ настроек не показывает ошибку после отключения портала', async () => {
    auth.role = 'admin'
    let rejectSettings!: (err: unknown) => void
    api.getSecuritySettings.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectSettings = reject
        }),
    )

    const view = renderPage()
    await waitFor(() => expect(api.getSecuritySettings).toHaveBeenCalled())

    features.clientPortal = false
    view.rerender(pageTree())
    rejectSettings(new api.ApiError('Поздняя ошибка настроек', 500))
    await act(async () => {
      await Promise.resolve()
    })

    expect(notif.error).not.toHaveBeenCalled()
  })
})
