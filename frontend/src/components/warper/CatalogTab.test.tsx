// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CatalogTab from './CatalogTab'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  addWarperCatalog: vi.fn(async () => ({ message: 'ok' })),
  getWarperCatalogInstalled: vi.fn<() => Promise<unknown>>(),
  refreshWarperCatalog: vi.fn(async () => ({ message: 'ok' })),
  removeWarperCatalog: vi.fn(async () => ({ message: 'ok' })),
  searchWarperCatalog: vi.fn<() => Promise<unknown>>(),
  showWarperCatalog: vi.fn(async () => ({ name: 'x', count: 0, domains: [] })),
  updateWarperCatalog: vi.fn(async () => ({ message: 'ok' })),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: { id: 1, name: 'node' } }) }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const health = {
  installed: true,
  active: true,
  conflict_antizapret_warp: false,
} as WarperHealthResponse

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('CatalogTab: список установленных каталогов', () => {
  it('ошибка чтения не выдаётся за «Каталоги не добавлены» и даёт повторить', async () => {
    api.getWarperCatalogInstalled.mockRejectedValueOnce(new Error('Агент узла недоступен'))
    api.searchWarperCatalog.mockResolvedValueOnce({ items: [{ name: 'netflix', installed: true }] })

    render(<CatalogTab health={health} />)

    expect(await screen.findByText('Не удалось получить список каталогов')).toBeTruthy()
    expect(screen.getByText('Агент узла недоступен')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText(/Каталоги не добавлены/)).toBeNull()
    expect(await screen.findByText('Добавлен')).toBeTruthy()
  })

  it('пока список установленных не загружен, «Добавить» недоступна', async () => {
    api.getWarperCatalogInstalled.mockRejectedValueOnce(new Error('Агент узла недоступен'))
    api.searchWarperCatalog.mockResolvedValueOnce({ items: [{ name: 'tiktok' }] })

    render(<CatalogTab health={health} />)

    const addButton = await screen.findByRole('button', { name: /Добавить/ })
    expect(addButton.getAttribute('disabled')).not.toBeNull()
  })
})
