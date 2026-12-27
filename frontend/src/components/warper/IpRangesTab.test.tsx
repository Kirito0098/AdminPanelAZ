// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import IpRangesTab from './IpRangesTab'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  getWarperIpRanges: vi.fn(async () => ({ content: '10.0.0.0/8\n', ranges: [] })),
  getWarperSubnets: vi.fn<() => Promise<{ subnets?: { route_mode?: string } }>>(async () => ({
    subnets: { route_mode: 'all_vpn' },
  })),
  getWarperAutoResolve: vi.fn(async () => ({ enabled: false })),
  getWarperIpRoutes: vi.fn(async () => ({ routes: [] })),
  saveWarperIpRangesText: vi.fn(async () => ({ message: 'ok' })),
  setWarperIpExport: vi.fn(async () => ({ message: 'ok' })),
  setWarperIpRouteMode: vi.fn(async () => ({ message: 'ok' })),
  setWarperAutoResolve: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveSync: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveClean: vi.fn(async () => ({ message: 'ok' })),
  postWarperClearIpRoutes: vi.fn(async () => ({ message: 'ok' })),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
const node = vi.hoisted(() => ({ active: { id: 1, name: 'node-a' } }))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: node.active }) }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

const health = {
  installed: true,
  active: true,
  conflict_antizapret_warp: false,
} as WarperHealthResponse

afterEach(cleanup)

beforeEach(() => {
  node.active = { id: 1, name: 'node-a' }
  vi.clearAllMocks()
  api.getWarperIpRanges.mockReset()
  api.getWarperIpRanges.mockResolvedValue({ content: '10.0.0.0/8\n', ranges: [] })
  api.getWarperSubnets.mockReset()
  api.getWarperSubnets.mockResolvedValue({ subnets: { route_mode: 'all_vpn' } })
  api.setWarperIpRouteMode.mockReset()
  api.setWarperIpRouteMode.mockResolvedValue({ message: 'ok' })
})

describe('IpRangesTab: режим маршрутизации подсетей', () => {
  it('читает route_mode узла вместо жёсткого «Только AntiZapret»', async () => {
    render(<IpRangesTab health={health} />)

    expect(await screen.findByText('Весь VPN')).toBeTruthy()
    expect(api.getWarperSubnets).toHaveBeenCalled()
  })

  it('при смене узла сбрасывает режим и не даёт применить старый, если подсети не загрузились', async () => {
    api.getWarperSubnets
      .mockResolvedValueOnce({ subnets: { route_mode: 'all_vpn' } })
      .mockRejectedValueOnce(new Error('Агент узла не ответил'))
    const { rerender } = render(<IpRangesTab health={health} />)
    expect(await screen.findByText('Весь VPN')).toBeTruthy()

    node.active = { id: 2, name: 'node-b' }
    rerender(<IpRangesTab health={health} />)

    expect(await screen.findByText('Агент узла не ответил')).toBeTruthy()
    const apply = screen.getByRole('button', { name: 'Применить режим' }) as HTMLButtonElement
    expect(apply.disabled).toBe(true)
    expect(screen.queryByText('Весь VPN')).toBeNull()
    fireEvent.click(apply)
    expect(api.setWarperIpRouteMode).not.toHaveBeenCalled()
  })

  it('блокирует применение, если узел не сообщил route_mode', async () => {
    api.getWarperSubnets.mockResolvedValueOnce({ subnets: {} })

    render(<IpRangesTab health={health} />)

    expect(await screen.findByText('Узел не сообщил режим маршрутизации')).toBeTruthy()
    const apply = screen.getByRole('button', { name: 'Применить режим' }) as HTMLButtonElement
    expect(apply.disabled).toBe(true)
  })
})

describe('IpRangesTab: список подсетей не теряется', () => {
  const field = () => screen.getByPlaceholderText(/IP-подсети/) as HTMLTextAreaElement

  it('после ошибки загрузки поле закрыто, а «Повторить» загружает список', async () => {
    api.getWarperIpRanges.mockRejectedValueOnce(new Error('Агент узла не ответил'))
    render(<IpRangesTab health={health} />)

    const retry = await screen.findByRole('button', { name: 'Повторить' })
    expect(field().disabled).toBe(true)

    fireEvent.click(retry)
    await waitFor(() => expect(field().value).toBe('10.0.0.0/8'))
    expect(field().disabled).toBe(false)
  })

  it('«Обновить» не затирает несохранённый текст', async () => {
    render(<IpRangesTab health={health} />)
    await waitFor(() => expect(field().value).toBe('10.0.0.0/8'))
    fireEvent.change(field(), { target: { value: '10.0.0.0/8\n192.0.2.0/24' } })

    fireEvent.click(screen.getAllByRole('button', { name: 'Обновить' })[0])

    await waitFor(() => expect(api.getWarperIpRanges).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(field().value).toBe('10.0.0.0/8\n192.0.2.0/24'))
  })
})
