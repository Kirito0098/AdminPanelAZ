// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useUsersList } from './useUsersList'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  }
  return { ApiError, getUsers: vi.fn() }
})

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

beforeEach(() => {
  api.getUsers.mockReset()
  notif.error.mockClear()
})

describe('useUsersList: ошибка загрузки списка', () => {
  it('отдаёт ошибку и снимает её после успешного повтора', async () => {
    api.getUsers.mockRejectedValueOnce(new api.ApiError('Список абонентов недоступен'))

    const { result } = renderHook(() => useUsersList())
    await waitFor(() => expect(result.current.loading).toBe(false))

    expect(result.current.loadError).toBe('Список абонентов недоступен')
    expect(result.current.users).toHaveLength(0)

    api.getUsers.mockResolvedValueOnce([{ id: 1, username: 'andrew' }])
    await act(async () => {
      await result.current.reloadUsers()
    })

    expect(result.current.loadError).toBeNull()
    expect(result.current.users).toHaveLength(1)
  })

  it('сбой повторной загрузки не стирает уже полученный список', async () => {
    api.getUsers.mockResolvedValueOnce([{ id: 1, username: 'andrew' }])

    const { result } = renderHook(() => useUsersList())
    await waitFor(() => expect(result.current.users).toHaveLength(1))

    api.getUsers.mockRejectedValueOnce(new api.ApiError('Сервер перезапускается'))
    await act(async () => {
      await result.current.reloadUsers()
    })

    expect(result.current.loadError).toBe('Сервер перезапускается')
    expect(result.current.users).toHaveLength(1)
    expect(notif.error).toHaveBeenCalledWith('Сервер перезапускается')
  })
})
