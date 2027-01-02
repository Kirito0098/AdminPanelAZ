// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ProxyDestinationLine from './ProxyDestinationLine'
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

it('компактная строка показывает кэш только при сбое и не переносит его на другой прокси', async () => {
  const line = (target: Node) => (
    <MemoryRouter>
      <ProxyDestinationLine node={target} />
    </MemoryRouter>
  )
  let finish!: (value: ProxyStatusResponse) => void
  api.getProxyNodeStatus
    .mockRejectedValueOnce(new api.ApiError('offline', 502))
    .mockReturnValueOnce(
      new Promise<ProxyStatusResponse>((resolve) => {
        finish = resolve
      }),
    )
    .mockResolvedValueOnce({ installed: true, destination_ip: null })
  const { rerender } = render(line(node))
  await screen.findByText('1.1.1.1')
  rerender(line({ ...node, id: 6, destination_ip: '192.0.2.6' }))
  expect(screen.getByRole('status').textContent).not.toContain('1.1.1.1')
  expect(screen.getByRole('status').textContent).not.toContain('192.0.2.6')
  await act(async () => rerender(line({ ...node, id: 7, destination_ip: '192.0.2.7' })))
  await act(async () => finish({ installed: true, destination_ip: '192.0.2.106' }))
  expect(screen.getByRole('status').textContent).not.toContain('192.0.2.')
  expect(api.getProxyNodeStatus).toHaveBeenLastCalledWith(7)
})

describe('ProxyNodePanel: DESTINATION во время обновления статуса', () => {
  it('отличает сбой диагностики от пустого адреса и восстанавливается после повторной проверки', async () => {
    api.getProxyNodeStatus.mockRejectedValueOnce(new api.ApiError('agent unavailable', 502))
    api.putProxyNodeStatus
      .mockResolvedValueOnce({ installed: true, destination_ip: null })
      .mockRejectedValueOnce(new api.ApiError('agent offline', 502))
      .mockResolvedValueOnce({ installed: true, destination_ip: '192.0.2.10' })
    render(<ProxyNodePanel node={node} />)

    const refresh = () => fireEvent.click(screen.getByRole('button', { name: /Статус/ }))
    expect((await screen.findByRole('alert')).textContent).toContain('agent unavailable')
    expect(screen.queryByRole('textbox')).toBeNull()
    refresh()
    expect(await screen.findByDisplayValue('')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByText('1.1.1.1')).toBeNull()
    refresh()
    expect((await screen.findByRole('alert')).textContent).toContain('agent offline')
    refresh()
    await screen.findByDisplayValue('192.0.2.10')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('при смене прокси сбрасывает черновик и игнорирует запоздалый ответ', async () => {
    let finish!: (value: ProxyStatusResponse) => void
    api.putProxyNodeStatus.mockReturnValueOnce(
      new Promise<ProxyStatusResponse>((resolve) => {
        finish = resolve
      }),
    )
    const { rerender } = render(<ProxyNodePanel node={node} />)
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: '192.0.2.11' } })
    fireEvent.click(screen.getByRole('button', { name: /Статус/ }))
    api.getProxyNodeStatus.mockResolvedValueOnce({ installed: true, destination_ip: '192.0.2.12' })
    rerender(<ProxyNodePanel node={{ ...node, id: 6, name: 'proxy-b' }} />)
    await screen.findByDisplayValue('192.0.2.12')
    await act(async () => finish({ installed: true, destination_ip: '192.0.2.13' }))
    expect(notif.success).not.toHaveBeenCalled()
    expect(screen.queryByText('192.0.2.13')).toBeNull()
    expect(screen.getByDisplayValue('192.0.2.12')).toBeTruthy()
  })

  it('ответ кнопки «Статус» не затирает несохранённый ввод', async () => {
    render(<ProxyNodePanel node={node} />)
    const input = (await screen.findByLabelText('IP назначения')) as HTMLInputElement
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
  fireEvent.change(await screen.findByLabelText('IP назначения'), { target: { value: '2.2.2.2' } })
  fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))

  const dialog = await screen.findByRole('dialog')
  for (const part of ['proxy-a', '1.1.1.1', '2.2.2.2']) expect(dialog.textContent).toContain(part)
  expect(api.putProxyDestination).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Сменить адрес' }))
  await waitFor(() => expect(api.putProxyDestination).toHaveBeenCalledWith(5, '2.2.2.2'))
})
