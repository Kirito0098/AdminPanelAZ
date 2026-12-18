// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import AccessRequests from '@/tg-mini/pages/AccessRequests'
import type { AccessRequestResponse } from '@/types'

const request = (overrides: Partial<AccessRequestResponse>): AccessRequestResponse => ({
  id: 11,
  request_type: 'new_user',
  user_id: null,
  telegram_id: '777',
  telegram_username: 'ivan',
  telegram_name: 'Ivan',
  requested_count: 1,
  user_note: null,
  status: 'pending',
  reviewed_by_id: null,
  reviewed_at: null,
  reject_reason: null,
  delivered_at: null,
  receipt_file_id: null,
  created_at: '2026-12-12T10:00:00',
  ...overrides,
})

const api = vi.hoisted(() => ({
  listRequests: vi.fn<() => Promise<unknown>>(),
  getRequestsCount: vi.fn(async () => 1),
  approveRequest: vi.fn(),
  rejectRequest: vi.fn(),
  getRequestReceipt: vi.fn(),
  listPresets: vi.fn(async () => []),
  getTgNodes: vi.fn(async () => ({
    active_node_id: 1,
    nodes: [
      {
        id: 1,
        name: 'Германия',
        host: '127.0.0.1',
        port: 9100,
        status: 'online',
        is_local: true,
        transport: 'http',
        mtls_enabled: false,
        node_kind: 'vpn',
        is_active: true,
        ha_role: null,
        ha_primary_name: null,
        last_seen_at: null,
        metadata: {},
      },
    ],
  })),
}))

vi.mock('@/api/users', () => ({
  listRequests: api.listRequests,
  getRequestsCount: api.getRequestsCount,
  approveRequest: api.approveRequest,
  rejectRequest: api.rejectRequest,
  getRequestReceipt: api.getRequestReceipt,
  listPresets: api.listPresets,
}))
vi.mock('@/tg-mini/api', () => ({ getTgNodes: api.getTgNodes }))
vi.mock('@/tg-mini/context/TgAuthContext', () => ({ useTgAuth: () => ({ features: {} }) }))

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
  api.approveRequest.mockReset()
})

beforeEach(() => {
  api.listRequests.mockResolvedValue([])
})

describe('AccessRequests approval', () => {
  it('shows a server error inside the open dialog instead of behind it', async () => {
    api.listRequests.mockResolvedValueOnce([request({ request_type: 'new_user' })])
    api.approveRequest.mockRejectedValueOnce(
      new ApiError('Этот Telegram уже привязан к bob', 409),
    )
    render(<AccessRequests />)

    fireEvent.click(await screen.findByRole('button', { name: /Одобрить/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Одобрить' }))

    expect(await within(dialog).findByText(/уже привязан к bob/)).toBeTruthy()
  })

  it('asks for the extension date and sends access_until like the panel', async () => {
    api.listRequests.mockResolvedValueOnce([request({ request_type: 'extend_access' })])
    api.approveRequest.mockResolvedValueOnce(request({ status: 'approved' }))
    render(<AccessRequests />)

    fireEvent.click(await screen.findByRole('button', { name: /Одобрить/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Продлить доступ')).toBeTruthy()
    const dateInput = within(dialog).getByLabelText('Продлить до') as HTMLInputElement
    expect(dateInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Одобрить' }))

    await waitFor(() => expect(api.approveRequest).toHaveBeenCalledTimes(1))
    const [, payload] = api.approveRequest.mock.calls[0] as [number, Record<string, unknown>]
    expect(payload).toEqual({ access_until: expect.stringMatching(/T\d{2}:\d{2}:\d{2}/) })
    expect(payload).not.toHaveProperty('days')
  })

  it('lets the admin choose the config count, prefilled from the request', async () => {
    api.listRequests.mockResolvedValueOnce([
      request({ request_type: 'add_config', requested_count: 3 }),
    ])
    api.approveRequest.mockResolvedValueOnce(request({ status: 'approved' }))
    render(<AccessRequests />)

    fireEvent.click(await screen.findByRole('button', { name: /Одобрить/ }))
    const dialog = await screen.findByRole('dialog')
    const countInput = within(dialog).getByLabelText('Количество конфигов') as HTMLInputElement
    expect(countInput.value).toBe('3')

    fireEvent.change(countInput, { target: { value: '2' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Одобрить' }))

    await waitFor(() => expect(api.approveRequest).toHaveBeenCalledTimes(1))
    const [, payload] = api.approveRequest.mock.calls[0] as [number, Record<string, unknown>]
    expect(payload).toEqual({ count: 2 })
  })
})

describe('AccessRequests error state', () => {
  it('shows a retry and no empty state when the queue fails to load', async () => {
    api.listRequests.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<AccessRequests />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет заявок')).toBeNull()
  })
})

describe('AccessRequests queue header', () => {
  it('does not pretend a truncated list is whole', async () => {
    api.getRequestsCount.mockResolvedValueOnce(123)
    api.listRequests.mockResolvedValueOnce([request({ request_type: 'new_user' })])
    render(<AccessRequests />)

    const header = await screen.findByText((content) =>
      /\b123\b/.test(content) && /\b1\b/.test(content),
    )
    expect(header.textContent).toContain('123')
  })
})
