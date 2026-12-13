// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AccessRequestsDialog from './AccessRequestsDialog'
import type { AccessRequestResponse } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getUsers: vi.fn(async () => []),
}))

const usersApi = vi.hoisted(() => ({
  approveRequest: vi.fn(async () => ({})),
  getRequestReceipt: vi.fn(),
  getRequestsCount: vi.fn(async () => 1),
  listRequests: vi.fn(),
  rejectRequest: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationCenterContext', () => ({
  useNotificationCenter: () => ({ pendingRequestsCount: 1 }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))

function addConfigRequest(count: number): AccessRequestResponse {
  return {
    id: 7,
    telegram_id: '1007',
    telegram_username: 'user7',
    telegram_name: 'User 7',
    request_type: 'add_config',
    requested_count: count,
    status: 'pending',
    created_at: '2026-12-12T00:00:00',
    receipt_file_id: null,
  } as unknown as AccessRequestResponse
}

const baseProps = {
  onOpenChange: vi.fn(),
  focusRequestId: null,
  onCountChange: vi.fn(),
  onUsersChanged: vi.fn(),
}

beforeEach(() => {
  usersApi.approveRequest.mockClear()
  usersApi.listRequests.mockReset()
})

afterEach(cleanup)

describe('AccessRequestsDialog: одобрение add_config', () => {
  it('шлёт запрошенное число конфигов, а не фиксированную единицу', async () => {
    usersApi.listRequests.mockResolvedValue([addConfigRequest(3)])
    render(<AccessRequestsDialog {...baseProps} open />)

    fireEvent.click(await screen.findByRole('button', { name: 'Одобрить' }))

    await waitFor(() => expect(usersApi.approveRequest).toHaveBeenCalledTimes(1))
    expect(usersApi.approveRequest).toHaveBeenCalledWith(7, { count: 3 })
  })

  it('для заявки без requested_count оставляет один конфиг', async () => {
    usersApi.listRequests.mockResolvedValue([{ ...addConfigRequest(1), requested_count: undefined }])
    render(<AccessRequestsDialog {...baseProps} open />)

    fireEvent.click(await screen.findByRole('button', { name: 'Одобрить' }))

    await waitFor(() => expect(usersApi.approveRequest).toHaveBeenCalledTimes(1))
    expect(usersApi.approveRequest).toHaveBeenCalledWith(7, { count: 1 })
  })
})
