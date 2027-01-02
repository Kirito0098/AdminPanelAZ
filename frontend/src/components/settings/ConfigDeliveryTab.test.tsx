// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ConfigDeliveryTab from './ConfigDeliveryTab'
import type { SecuritySettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getSecuritySettings: vi.fn<() => Promise<unknown>>(),
  updateSecuritySettings: vi.fn<() => Promise<unknown>>(),
}))

const portal = vi.hoisted(() => ({
  getPortalAppLinks: vi.fn(async () => ({ links: {}, defaults: {}, warnings: [] })),
  updatePortalAppLinks: vi.fn(async () => ({ links: {}, defaults: {}, warnings: [] })),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/portal', () => portal)
const enabled = vi.hoisted(() => new Set(['openvpn', 'security', 'routing']))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: (key: string) => enabled.has(key) }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/components/settings/RouteResultsPanel', () => ({
  default: () => <div data-testid="route-results" />,
}))

afterEach(() => {
  cleanup()
  enabled.add('security')
  vi.clearAllMocks()
})

describe('ConfigDeliveryTab: ошибка загрузки настроек выдачи', () => {
  it('показывает файлы без обращения к отключённому API безопасности', () => {
    enabled.delete('security')
    render(
      <MemoryRouter>
        <ConfigDeliveryTab part="routes" />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('route-results')).toBeTruthy()
    expect(api.getSecuritySettings).not.toHaveBeenCalled()
    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
  })

  it('показывает ошибку с «Повторить» и не прячет карточку ссылок на приложения', async () => {
    api.getSecuritySettings.mockRejectedValueOnce(new api.ApiError('Нет доступа к настройкам', 500))

    render(
      <MemoryRouter>
        <ConfigDeliveryTab part="public" />
        <ConfigDeliveryTab part="apps" />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Не удалось загрузить настройки выдачи')).toBeTruthy()
    expect(screen.getByText('Нет доступа к настройкам')).toBeTruthy()
    expect(screen.getByText('Ссылки на приложения')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
  })

  it('«Повторить» действительно перезапрашивает настройки', async () => {
    api.getSecuritySettings
      .mockRejectedValueOnce(new api.ApiError('Нет доступа к настройкам', 500))
      .mockResolvedValueOnce({
        public_download_enabled: false,
      } as unknown as SecuritySettings)

    render(
      <MemoryRouter>
        <ConfigDeliveryTab part="public" />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByTestId('route-results')).toBeTruthy()
    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    expect(api.getSecuritySettings).toHaveBeenCalledTimes(2)
  })
})
