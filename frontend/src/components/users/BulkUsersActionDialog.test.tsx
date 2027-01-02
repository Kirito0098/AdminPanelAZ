// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BulkUsersActionDialog from './BulkUsersActionDialog'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
}))

const usersApi = vi.hoisted(() => ({
  previewUserDelete: vi.fn(async () => ({mode:'bulk-transfer-v2',revision:'abc',remove:0,transfer:2,nodes:1,planned:0})),
  bulkUsers: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => ({...api,...usersApi}))
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const users = (ids: number[]) => ids.map((id) => ({ id, username: `u${id}` }))

const okResult = {
  total: 2,
  succeeded: 2,
  pending: 0,
  transferred: 0,
  failed: [],
  warnings: [],
  notified: 0,
  notify_task_id: null,
}

beforeEach(() => {
  usersApi.bulkUsers.mockReset()
  usersApi.bulkUsers.mockResolvedValue(okResult)
  notif.success.mockClear()
  notif.error.mockClear()
})

afterEach(cleanup)

describe('BulkUsersActionDialog: снимок выборки', () => {
  it('после частичного успеха разрешает повторить только для неуспешных записей исходной выборки', async () => {
    usersApi.bulkUsers.mockResolvedValueOnce({
      ...okResult, succeeded: 1, failed: [{ user_id: 2, username: 'u2', error: 'failed' }],
    })
    const onDone = vi.fn()
    const view = render(
      <BulkUsersActionDialog open onOpenChange={vi.fn()} targets={users([1, 2])} onDone={onDone} />,
    )

    expect(screen.getByText('Абонентов в выборке: 2')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /: \d+$/ }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'extend',
      user_ids: [1, 2],
    })
    expect(onDone).toHaveBeenCalledTimes(1)
    expect(await screen.findByText(/failed/)).toBeTruthy()

    view.rerender(
      <BulkUsersActionDialog open onOpenChange={vi.fn()} targets={users([1, 2, 3, 4])} onDone={onDone} />,
    )

    expect(screen.queryByRole('button', { name: /: \d+$/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /· 1$/ }))
    fireEvent.click(screen.getByRole('button', { name: /: 1$/ }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(2))
    expect(usersApi.bulkUsers.mock.calls[1][0]).toMatchObject({
      action: 'extend',
      user_ids: [2],
    })
  })
})

describe('BulkUsersActionDialog: лимит трафика', () => {
  function renderLimit(initial = '') {
    const view = render(
      <BulkUsersActionDialog open onOpenChange={vi.fn()} targets={users([1])} onDone={vi.fn()} />,
    )
    fireEvent.change(screen.getByLabelText('Действие'), {
      target: { value: 'set_traffic_limit' },
    })
    const input = screen.getByLabelText('Лимит, ГБ (пусто — снять)')
    if (initial) fireEvent.change(input, { target: { value: initial } })
    return { view, input }
  }

  it.each(['abc', '-1', '0', '10abc'])('не отправляет мусорный ввод %j и не снимает лимит', async (raw) => {
    const { input } = renderLimit(raw)

    const button = screen.getByRole('button', { name: /: \d+$/ }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(screen.getByText(/положительное число/i)).toBeTruthy()
    fireEvent.click(button)
    expect(usersApi.bulkUsers).not.toHaveBeenCalled()
    expect((input as HTMLInputElement).value).toBe(raw)
  })

  it('отправляет положительный лимит в байтах', async () => {
    renderLimit('100')

    fireEvent.click(screen.getByRole('button', { name: /: \d+$/ }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'set_traffic_limit',
      user_ids: [1],
      traffic_limit_bytes: 100 * 1024 ** 3,
    })
  })

  it('пустое поле снимает лимит как null', async () => {
    renderLimit('')

    fireEvent.click(screen.getByRole('button', { name: /: \d+$/ }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'set_traffic_limit',
      user_ids: [1],
      traffic_limit_bytes: null,
    })
  })
})

describe('BulkUsersActionDialog: удаление', () => {
  const chooseDelete = () =>
    fireEvent.change(screen.getByLabelText('Действие'), { target: { value: 'delete' } })
  const submitButton = () =>
    screen.getByRole('button', { name: /^Удалить/ }) as HTMLButtonElement

  it('не разрешает удаление по устаревшему предпросмотру', async () => {
    usersApi.previewUserDelete.mockResolvedValueOnce({mode:'individual',revision:'old',remove:1,transfer:0,nodes:1,planned:0})
    render(<BulkUsersActionDialog open onOpenChange={vi.fn()} targets={users([1])} onDone={vi.fn()} />)
    chooseDelete()
    fireEvent.change(document.getElementById('bulkDeletePhrase')!, { target: { value: 'УДАЛИТЬ' } })
    await waitFor(() => expect(usersApi.previewUserDelete).toHaveBeenCalledWith([1], 'bulk'))
    expect(submitButton().disabled).toBe(true)
    expect(usersApi.bulkUsers).not.toHaveBeenCalled()
  })

  it('обновляет список при фоновой очистке без уведомления о завершении', async () => {
    const onDone = vi.fn()
    usersApi.bulkUsers.mockResolvedValueOnce({ ...okResult, total: 1, succeeded: 0, pending: 1 })
    render(<BulkUsersActionDialog open onOpenChange={vi.fn()} targets={users([2])} onDone={onDone} />)
    chooseDelete()
    fireEvent.change(document.getElementById('bulkDeletePhrase')!, { target: { value: 'УДАЛИТЬ' } })
    await waitFor(() => expect(submitButton().disabled).toBe(false))
    fireEvent.click(submitButton())
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1))
    expect(notif.success).not.toHaveBeenCalled()
  })

  it('отправляет число и фразу только после ввода фразы, а при новом открытии сбрасывает действие', async () => {
    const props = { onOpenChange: vi.fn(), targets: users([1, 2]), onDone: vi.fn() }
    const view = render(<BulkUsersActionDialog open {...props} />)
    chooseDelete()
    expect(submitButton().disabled).toBe(true)

    fireEvent.change(document.getElementById('bulkDeletePhrase')!, { target: { value: 'УДАЛИТЬ' } })
    await waitFor(() => expect(submitButton().disabled).toBe(false))
    fireEvent.click(submitButton())
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'delete',
      user_ids: [1, 2],
      delete_revision:'abc',
      confirm_count: 2,
      confirm_phrase: 'УДАЛИТЬ',
    })

    view.rerender(<BulkUsersActionDialog open={false} {...props} />)
    view.rerender(<BulkUsersActionDialog open {...props} />)
    expect((screen.getByLabelText('Действие') as HTMLSelectElement).value).toBe('extend')
  })
})
