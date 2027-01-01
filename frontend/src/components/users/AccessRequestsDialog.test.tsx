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
  getRequestsCount: vi.fn(async () => 0),
  listRequests: vi.fn(async () => [] as AccessRequestResponse[]),
  rejectRequest: vi.fn(),
}))

const center = vi.hoisted(() => ({ count: 0 }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationCenterContext', () => ({
  usePendingRequestsCount: () => center.count,
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))

function request(id: number, requestedCount?: number): AccessRequestResponse {
  return {
    id,
    telegram_id: String(1000 + id),
    telegram_username: `user${id}`,
    telegram_name: `User ${id}`,
    request_type: 'add_config',
    requested_count: requestedCount,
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
  center.count = 0
  usersApi.approveRequest.mockClear()
  usersApi.listRequests.mockReset()
  usersApi.listRequests.mockResolvedValue([])
  usersApi.getRequestsCount.mockReset()
  usersApi.getRequestsCount.mockResolvedValue(0)
})

afterEach(cleanup)

describe('AccessRequestsDialog: загрузка списка', () => {
  it('на открытие делает по одному запросу списка и счётчика', async () => {
    render(<AccessRequestsDialog {...baseProps} open />)

    await waitFor(() => expect(usersApi.listRequests).toHaveBeenCalledTimes(1))
    expect(usersApi.getRequestsCount).toHaveBeenCalledTimes(1)
  })

  it('при закрытом диалоге изменение счётчика не тянет список заявок', async () => {
    const view = render(<AccessRequestsDialog {...baseProps} open={false} />)

    usersApi.listRequests.mockClear()
    usersApi.getRequestsCount.mockClear()
    center.count = 1
    view.rerender(<AccessRequestsDialog {...baseProps} open={false} />)

    await waitFor(() => expect(baseProps.onCountChange).toHaveBeenLastCalledWith(1))
    expect(usersApi.getRequestsCount).not.toHaveBeenCalled()
    expect(usersApi.listRequests).not.toHaveBeenCalled()
  })

  it('поле поиска остаётся на экране, даже если по запросу ничего не найдено', async () => {
    usersApi.listRequests.mockResolvedValueOnce([request(1)])
    render(<AccessRequestsDialog {...baseProps} open />)
    await screen.findByText('User 1')

    usersApi.listRequests.mockResolvedValue([])
    fireEvent.change(screen.getByLabelText('Поиск по заявкам'), { target: { value: 'zzz' } })

    await waitFor(() =>
      expect(usersApi.listRequests).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: 'zzz' }),
      ),
    )
    await waitFor(() => expect(screen.queryByText('User 1')).toBeNull())
    expect(screen.getByLabelText('Поиск по заявкам')).toBeTruthy()
  })

  it('ошибка списка показывает текст и «Повторить» вместо пустого состояния', async () => {
    usersApi.listRequests.mockRejectedValueOnce(new api.ApiError('Сервис заявок недоступен'))

    render(<AccessRequestsDialog {...baseProps} open />)

    expect(await screen.findByText('Сервис заявок недоступен')).toBeTruthy()
    expect(screen.queryByText('Нет ожидающих заявок')).toBeNull()
    const retry = screen.getByRole('button', { name: 'Повторить' })
    usersApi.listRequests.mockResolvedValueOnce([request(1)])
    fireEvent.click(retry)
    expect(await screen.findByText('User 1')).toBeTruthy()
  })

  it('ошибка счётчика не подменяет общий бейдж длиной отфильтрованной страницы', async () => {
    usersApi.listRequests.mockResolvedValueOnce([request(1)])
    usersApi.getRequestsCount.mockRejectedValueOnce(new Error('count failed'))
    const onCountChange = vi.fn()

    render(<AccessRequestsDialog {...baseProps} open onCountChange={onCountChange} />)
    await screen.findByText('User 1')
    await waitFor(() => expect(usersApi.getRequestsCount).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(onCountChange).not.toHaveBeenCalled())
  })

  it('медленный ответ прежнего запроса поиска не перезаписывает новый', async () => {
    let resolveOld!: (value: AccessRequestResponse[]) => void
    const oldQuery = new Promise<AccessRequestResponse[]>((resolve) => {
      resolveOld = resolve
    })
    usersApi.listRequests.mockResolvedValueOnce([request(900)])
    render(<AccessRequestsDialog {...baseProps} open />)
    await screen.findByText('User 900')

    usersApi.listRequests.mockImplementationOnce(() => oldQuery)
    fireEvent.change(screen.getByLabelText('Поиск по заявкам'), { target: { value: 'a' } })
    await waitFor(
      () =>
        expect(usersApi.listRequests).toHaveBeenLastCalledWith(
          expect.objectContaining({ q: 'a' }),
        ),
      { timeout: 1500 },
    )

    usersApi.listRequests.mockResolvedValueOnce([request(2)])
    fireEvent.change(screen.getByLabelText('Поиск по заявкам'), { target: { value: 'ab' } })
    await waitFor(
      () =>
        expect(usersApi.listRequests).toHaveBeenLastCalledWith(
          expect.objectContaining({ q: 'ab' }),
        ),
      { timeout: 1500 },
    )
    await screen.findByText('User 2')

    resolveOld([request(1)])
    await new Promise((resolve) => setTimeout(resolve, 25))
    expect(screen.getByText('User 2')).toBeTruthy()
    expect(screen.queryByText('User 1')).toBeNull()
  })
})

describe('AccessRequestsDialog: одобрение add_config', () => {
  it.each<[string, number | undefined, number]>([
    ['шлёт запрошенное число конфигов', 3, 3],
    ['для заявки без requested_count оставляет один конфиг', undefined, 1],
  ])('%s', async (_name, requestedCount, expectedCount) => {
    usersApi.listRequests.mockResolvedValue([request(7, requestedCount)])
    render(<AccessRequestsDialog {...baseProps} open />)

    fireEvent.click(await screen.findByRole('button', { name: 'Одобрить' }))

    await waitFor(() => expect(usersApi.approveRequest).toHaveBeenCalledTimes(1))
    expect(usersApi.approveRequest).toHaveBeenCalledWith(7, { count: expectedCount })
  })
})

it('keeps completed requests read-only and filters them separately from the pending count', async () => {
  const row = { ...request(42), status: 'rejected', reviewed_by_id: 3, reviewed_by_username: 'qa_admin', reject_reason: 'qa_reason' }
  usersApi.listRequests.mockResolvedValueOnce([request(1)]).mockResolvedValue([row])
  render(<AccessRequestsDialog {...baseProps} open />)
  await screen.findByText('User 1')
  fireEvent.click(screen.getByRole('button', { pressed: false }))
  await screen.findByText('qa_admin')
  expect(screen.getByText('qa_reason')).toBeTruthy()
  expect(document.querySelector('#access-request-42 button')).toBeNull()
  expect(usersApi.listRequests).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'history' }))
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'rejected' } })
  await screen.findByText('qa_admin')
  expect(usersApi.listRequests).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'rejected' }))
  expect(usersApi.getRequestsCount).toHaveBeenLastCalledWith('pending')
})
