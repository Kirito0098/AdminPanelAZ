// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WarperUpdatesSection from './WarperUpdatesSection'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  checkWarperUpdates: vi.fn<() => Promise<Record<string, unknown>>>(),
  openWarperUpdateStream: vi.fn(),
}))

const node = vi.hoisted(() => ({
  active: { id: 1, name: 'node-a' } as { id: number; name: string },
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: node.active }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm: () => void | Promise<void> }) => {
      void options.onConfirm()
    },
    dialogProps: null,
  }),
}))

const health = {
  installed: true,
  active: true,
  conflict_antizapret_warp: false,
} as WarperHealthResponse

beforeEach(() => {
  node.active = { id: 1, name: 'node-a' }
  vi.clearAllMocks()
  api.checkWarperUpdates.mockResolvedValue({
    update_available: true,
    current: '1.0',
    remote: '1.1',
  })
  api.openWarperUpdateStream.mockReturnValue({
    close: vi.fn(),
    reconnect: vi.fn(),
  })
})

afterEach(cleanup)

describe('WarperUpdatesSection: смена активного узла во время обновления', () => {
  it('сбрасывает прогресс и лог прошлого узла и снова разрешает действия', async () => {
    const { rerender } = render(<WarperUpdatesSection health={health} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Установить обновление' }))

    await waitFor(() => expect(api.openWarperUpdateStream).toHaveBeenCalled())
    const [onEvent] = api.openWarperUpdateStream.mock.calls[0] as [
      (event: Record<string, unknown>) => void,
    ]
    act(() => {
      onEvent({ event: 'log', line: 'log from node-a' })
    })
    expect(screen.getByText('log from node-a')).toBeTruthy()

    node.active = { id: 2, name: 'node-b' }
    rerender(<WarperUpdatesSection health={health} />)

    await waitFor(() => expect(api.checkWarperUpdates).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('log from node-a')).toBeNull()
    expect(screen.queryByRole('status', { name: 'Обновление AZ-WARP...' })).toBeNull()
    expect(
      (screen.getByRole('button', { name: 'Установить обновление' }) as HTMLButtonElement).disabled,
    ).toBe(false)
  })
})
