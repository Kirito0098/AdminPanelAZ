// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {MemoryRouter} from 'react-router-dom'
import PortalAppLinksCard from './PortalAppLinksCard'

const portal = vi.hoisted(() => ({
  getPortalAppLinks: vi.fn<() => Promise<unknown>>(),
  updatePortalAppLinks: vi.fn<() => Promise<unknown>>(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ isEnabled: () => false }) }))
vi.mock('@/api/portal', () => portal)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('PortalAppLinksCard: неудачная загрузка', () => {
  it('не рисует пустую форму (её сохранение затёрло бы настроенные ссылки)', async () => {
    portal.getPortalAppLinks.mockRejectedValueOnce(new Error('Панель перезапускается'))

    render(<MemoryRouter><PortalAppLinksCard /></MemoryRouter>)

    expect(await screen.findByText('Не удалось загрузить ссылки')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(document.querySelectorAll('input')).toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Сохранить' })).toBeNull()
    expect(portal.updatePortalAppLinks).not.toHaveBeenCalled()
  })

  it('«Повторить» загружает форму заново', async () => {
    portal.getPortalAppLinks
      .mockRejectedValueOnce(new Error('Панель перезапускается'))
      .mockResolvedValueOnce({ links: {}, defaults: {}, warnings: [] })

    render(<MemoryRouter><PortalAppLinksCard /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('Ссылки на приложения')).toBeTruthy()
    expect(document.querySelectorAll('input').length).toBeGreaterThan(0)
    expect(portal.getPortalAppLinks).toHaveBeenCalledTimes(2)
  })
})
