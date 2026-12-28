// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ProxyNodePanel from './ProxyNodePanel'
import type { Node, ProxyStatusResponse } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getProxyNodeStatus: vi.fn<() => Promise<ProxyStatusResponse>>(),
  putProxyNodeStatus: vi.fn<() => Promise<ProxyStatusResponse>>(),
  putProxyDestination: vi.fn<() => Promise<ProxyStatusResponse>>(),
  updateNode: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const node = {
  id: 5,
  name: 'proxy-a',
  destination_ip: '1.1.1.1',
  linked_vpn_node_id: null,
} as unknown as Node

beforeEach(() => {
  vi.clearAllMocks()
  api.getProxyNodeStatus.mockResolvedValue({ installed: true, destination_ip: '1.1.1.1' })
})

afterEach(cleanup)

describe('ProxyNodePanel: DESTINATION во время обновления статуса', () => {
  it('ответ кнопки «Статус» не затирает несохранённый ввод', async () => {
    render(<ProxyNodePanel node={node} />)
    const input = (await screen.findByLabelText('DESTINATION IP')) as HTMLInputElement
    fireEvent.change(input, { target: { value: '2.2.2.2' } })

    let resolveStatus!: (value: ProxyStatusResponse) => void
    api.putProxyNodeStatus.mockReturnValueOnce(
      new Promise<ProxyStatusResponse>((resolve) => {
        resolveStatus = resolve
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: /Статус/ }))
    await waitFor(() => expect(api.putProxyNodeStatus).toHaveBeenCalled())

    act(() => {
      resolveStatus({ installed: true, destination_ip: '1.1.1.1' })
    })

    await waitFor(() => expect(notif.success).toHaveBeenCalled())
    expect(input.value).toBe('2.2.2.2')
  })
})

it('смена адреса назначения показывает «было → станет» и ждёт подтверждения', async () => {
  api.putProxyDestination.mockResolvedValue({ installed: true, destination_ip: '2.2.2.2' })
  render(<ProxyNodePanel node={node} />)
  fireEvent.change(await screen.findByLabelText('DESTINATION IP'), { target: { value: '2.2.2.2' } })
  fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))

  const dialog = await screen.findByRole('dialog')
  for (const part of ['proxy-a', '1.1.1.1', '2.2.2.2']) expect(dialog.textContent).toContain(part)
  expect(api.putProxyDestination).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Сменить адрес' }))
  await waitFor(() => expect(api.putProxyDestination).toHaveBeenCalledWith(5, '2.2.2.2'))
})
