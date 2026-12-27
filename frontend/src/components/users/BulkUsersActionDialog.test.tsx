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
  bulkUsers: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const okResult = {
  total: 2,
  succeeded: 2,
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
  it('повторное применение после очистки выбора шлёт исходных абонентов, а не весь фильтр', async () => {
    const onDone = vi.fn()
    const view = render(
      <BulkUsersActionDialog open explicitSelection onOpenChange={vi.fn()} userIds={[1, 2]} onDone={onDone} />,
    )

    expect(screen.getByText('Абонентов в выборке: 2')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'extend',
      user_ids: [1, 2],
    })
    expect(onDone).toHaveBeenCalledTimes(1)
    expect(await screen.findByText(/Успешно: 2/)).toBeTruthy()

    view.rerender(
      <BulkUsersActionDialog open explicitSelection onOpenChange={vi.fn()} userIds={[1, 2, 3, 4]} onDone={onDone} />,
    )

    expect(screen.getByText('Абонентов в выборке: 2')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(2))
    expect(usersApi.bulkUsers.mock.calls[1][0]).toMatchObject({
      action: 'extend',
      user_ids: [1, 2],
    })
  })
})

describe('BulkUsersActionDialog: лимит трафика', () => {
  function renderLimit(initial = '') {
    const view = render(
      <BulkUsersActionDialog open explicitSelection onOpenChange={vi.fn()} userIds={[1]} onDone={vi.fn()} />,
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

    const button = screen.getByRole('button', { name: 'Применить' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(screen.getByText(/положительное число/i)).toBeTruthy()
    fireEvent.click(button)
    expect(usersApi.bulkUsers).not.toHaveBeenCalled()
    expect((input as HTMLInputElement).value).toBe(raw)
  })

  it('отправляет положительный лимит в байтах', async () => {
    renderLimit('100')

    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'set_traffic_limit',
      user_ids: [1],
      traffic_limit_bytes: 100 * 1024 ** 3,
    })
  })

  it('пустое поле снимает лимит как null', async () => {
    renderLimit('')

    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))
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

  it('отправляет число и фразу только после ввода фразы, а при новом открытии сбрасывает действие', async () => {
    const props = { onOpenChange: vi.fn(), userIds: [1, 2], onDone: vi.fn(), explicitSelection: true }
    const view = render(<BulkUsersActionDialog open {...props} />)
    chooseDelete()
    expect(submitButton().disabled).toBe(true)

    fireEvent.change(document.getElementById('bulkDeletePhrase')!, { target: { value: 'УДАЛИТЬ' } })
    fireEvent.click(submitButton())
    await waitFor(() => expect(usersApi.bulkUsers).toHaveBeenCalledTimes(1))
    expect(usersApi.bulkUsers.mock.calls[0][0]).toMatchObject({
      action: 'delete',
      user_ids: [1, 2],
      confirm_count: 2,
      confirm_phrase: 'УДАЛИТЬ',
    })

    view.rerender(<BulkUsersActionDialog open={false} {...props} />)
    view.rerender(<BulkUsersActionDialog open {...props} />)
    expect((screen.getByLabelText('Действие') as HTMLSelectElement).value).toBe('extend')
  })

  it('не даёт удалить весь фильтр без отмеченных абонентов', () => {
    render(
      <BulkUsersActionDialog open onOpenChange={vi.fn()} userIds={[1, 2]} explicitSelection={false} onDone={vi.fn()} />,
    )
    chooseDelete()
    expect(submitButton().disabled).toBe(true)
    expect(document.getElementById('bulkDeletePhrase')).toBeNull()
  })
})
