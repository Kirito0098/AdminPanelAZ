// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodeUpdateDialog from '@/components/NodeUpdateDialog'
import type { Node } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  checkNodeUpdates: vi.fn(),
  applyNodeUpdate: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const node = {
  id: 1,
  name: 'node-1',
  host: '10.0.0.1',
  status: 'online',
  node_kind: 'vpn',
  is_local: false,
  transport: 'mtls',
  metadata: { agent_version: '1.17.0' },
} as unknown as Node

beforeEach(() => {
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  api.checkNodeUpdates.mockReset()
  api.checkNodeUpdates.mockResolvedValue({
    agent: {
      updates_available: true,
      commits_behind: 1,
      local_hash: 'a',
      remote_hash: 'b',
      diverged: false,
    },
  })
  api.applyNodeUpdate.mockReset()
  api.applyNodeUpdate.mockResolvedValue({ success: true, message: 'ok', restarting: true })
})

afterEach(cleanup)

describe('NodeUpdateDialog: перезапуск агента', () => {
  it('успешное обновление с перезапуском не показывается красной ошибкой', async () => {
    render(<NodeUpdateDialog node={node} open onOpenChange={vi.fn()} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Применить' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Подтвердить' }))

    await waitFor(() => expect(api.applyNodeUpdate).toHaveBeenCalledWith(1))
    await waitFor(() =>
      expect(notif.warning).toHaveBeenCalledWith(
        expect.stringContaining('Node agent перезапускается'),
      ),
    )
    expect(notif.error).not.toHaveBeenCalled()
  })

  it('ошибка повторной проверки сбрасывает старый результат и блокирует «Применить»', async () => {
    render(<NodeUpdateDialog node={node} open onOpenChange={vi.fn()} />)

    const applyButton = await screen.findByRole('button', { name: 'Применить' })
    await waitFor(() => expect((applyButton as HTMLButtonElement).disabled).toBe(false))
    expect(screen.getByText('1 коммит(ов)')).toBeTruthy()

    api.checkNodeUpdates.mockRejectedValueOnce(new api.ApiError('Узел недоступен'))
    fireEvent.click(screen.getByRole('button', { name: /Проверить/ }))

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Узел недоступен'))
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Применить' }) as HTMLButtonElement).disabled).toBe(
        true,
      ),
    )
    expect(screen.queryByText('1 коммит(ов)')).toBeNull()
    expect(screen.getByText('Узел недоступен')).toBeTruthy()
  })
})
