// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AutoResolveSection from './AutoResolveSection'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  getWarperAutoResolve: vi.fn<() => Promise<unknown>>(),
  getWarperIpRoutes: vi.fn(async () => ({ routes: [] })),
  postWarperClearIpRoutes: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveClean: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveSync: vi.fn(async () => ({ message: 'ok' })),
  setWarperAutoResolve: vi.fn(async () => ({ message: 'ok' })),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: { id: 1, name: 'node' } }) }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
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

describe('AutoResolveSection: ошибка загрузки ≠ «не поддерживается»', () => {
  it('разовый сбой даёт предупреждение с «Повторить», а не прячет контролы навсегда', async () => {
    api.getWarperAutoResolve.mockRejectedValueOnce(new Error('Таймаут агента узла'))

    render(<AutoResolveSection health={health} onRangesChanged={() => {}} />)

    expect(await screen.findByText('Не удалось загрузить настройки авто-резолва')).toBeTruthy()
    expect(screen.getByText('Таймаут агента узла')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText(/Недоступно на этом узле/)).toBeNull()
    expect(screen.getByRole('switch')).toBeTruthy()
  })

  it('«Повторить» действительно перезапрашивает и включает переключатель', async () => {
    api.getWarperAutoResolve
      .mockRejectedValueOnce(new Error('Таймаут агента узла'))
      .mockResolvedValueOnce({ enabled: true })

    render(<AutoResolveSection health={health} onRangesChanged={() => {}} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    const toggle = await screen.findByRole('switch')
    expect(toggle.getAttribute('aria-checked')).toBe('true')
    expect(api.getWarperAutoResolve).toHaveBeenCalledTimes(2)
  })

  it('настоящее «не поддерживается узлом» по-прежнему скрывает контролы', async () => {
    api.getWarperAutoResolve.mockRejectedValueOnce(
      new Error('get_auto_resolve недоступен в warper_api. Обновите AZ-WARP на узле (нужна версия ≥ 1.5.0).'),
    )

    render(<AutoResolveSection health={health} onRangesChanged={() => {}} />)

    expect(await screen.findByText(/Недоступно на этом узле/)).toBeTruthy()
    expect(screen.queryByRole('switch')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Повторить' })).toBeNull()
  })

  it('у переключателя есть доступное имя, а HA-реплика гасит его', async () => {
    api.getWarperAutoResolve.mockResolvedValue({ enabled: false })

    render(<AutoResolveSection health={health} readonly onRangesChanged={() => {}} />)

    const toggle = (await screen.findByRole('switch')) as HTMLButtonElement
    expect(toggle.getAttribute('aria-label')).toBe('Авто-резолв: выключен')
    expect(toggle.disabled).toBe(true)
  })
})
