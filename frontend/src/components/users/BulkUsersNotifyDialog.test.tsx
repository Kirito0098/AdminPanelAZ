// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BulkUsersNotifyDialog from './BulkUsersNotifyDialog'
import type { User } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getAdminNotifySettings: vi.fn(),
}))

const bulkApi = vi.hoisted(() => ({ startBulkNotify: vi.fn() }))

const features = vi.hoisted(() => ({ telegram: true }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => bulkApi)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: (key: string) => (key === 'telegram' ? features.telegram : true),
  }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }),
}))

function makeUser(id: number, username: string, telegramId: string | null): User {
  return { id, username, telegram_id: telegramId } as unknown as User
}

const users = [
  makeUser(1, 'alpha', '111'),
  makeUser(2, 'beta', '222'),
  makeUser(3, 'gamma', null),
]

function renderDialog(
  dialogUsers: User[] = users,
  selectedIds: number[] = [],
  onStarted = vi.fn(),
) {
  render(
    <MemoryRouter>
      <BulkUsersNotifyDialog
        open
        onOpenChange={() => {}}
        users={dialogUsers}
        selectedIds={selectedIds}
        onStarted={onStarted}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  features.telegram = true
  api.getAdminNotifySettings.mockResolvedValue({ bot_token_set: true })
  bulkApi.startBulkNotify.mockResolvedValue({ task_id: 'task-1' })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('BulkUsersNotifyDialog: область рассылки названа явно', () => {
  it('без выбора подставляет весь фильтр и показывает получателей с Telegram', () => {
    renderDialog()

    const filterScope = screen.getByRole('radio', { name: 'Всем в фильтре (3)' }) as HTMLInputElement
    expect(filterScope.checked).toBe(true)
    expect((screen.getByRole('radio', { name: 'Выбранные (0)' }) as HTMLInputElement).disabled).toBe(
      true,
    )
    expect(screen.getByText(/alpha, beta/)).toBeTruthy()
    expect(screen.queryByText(/gamma/)).toBeNull()
  })

  it('с выбором начинает с выбранных и переключается на фильтр', () => {
    renderDialog(users, [2])

    const selectedScope = screen.getByRole('radio', {
      name: 'Выбранные (1)',
    }) as HTMLInputElement
    expect(selectedScope.checked).toBe(true)
    expect(screen.getByText(/beta/)).toBeTruthy()
    expect(screen.queryByText(/alpha/)).toBeNull()

    fireEvent.click(screen.getByRole('radio', { name: 'Всем в фильтре (3)' }))

    expect(screen.getByText(/alpha, beta/)).toBeTruthy()
  })
})

describe('BulkUsersNotifyDialog: получатели и лимит 200', () => {
  it('отправляет только id абонентов с Telegram', async () => {
    renderDialog()
    fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'Привет' } })
    const submit = screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement
    await waitFor(() => expect(submit.disabled).toBe(false))

    fireEvent.click(submit)
    await waitFor(() =>
      expect(bulkApi.startBulkNotify).toHaveBeenCalledWith({ user_ids: [1, 2], text: 'Привет' }),
    )
  })

  it('220 абонентов, из них 200 с Telegram, отправляются без превышения лимита', async () => {
    const many: User[] = []
    for (let i = 1; i <= 200; i += 1) many.push(makeUser(i, `u${i}`, String(1000 + i)))
    for (let i = 201; i <= 220; i += 1) many.push(makeUser(i, `u${i}`, null))
    renderDialog(many)

    fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'Всем' } })
    const submit = screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement
    await waitFor(() => expect(submit.disabled).toBe(false))
    expect(screen.queryByText(/не более 200/)).toBeNull()

    fireEvent.click(submit)
    await waitFor(() => expect(bulkApi.startBulkNotify).toHaveBeenCalledTimes(1))
    const payload = bulkApi.startBulkNotify.mock.calls[0][0] as { user_ids: number[]; text: string }
    expect(payload.user_ids).toHaveLength(200)
    expect(payload.user_ids.every((id) => id <= 200)).toBe(true)
  })

  it('больше 200 получателей с Telegram блокирует отправку и показывает предупреждение', async () => {
    const many: User[] = []
    for (let i = 1; i <= 205; i += 1) many.push(makeUser(i, `u${i}`, String(1000 + i)))
    renderDialog(many)

    expect(screen.getByRole('alert').textContent).toMatch(/не более 200/)
    fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'Всем' } })
    const submit = screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    fireEvent.click(submit)
    expect(bulkApi.startBulkNotify).not.toHaveBeenCalled()
  })
})

describe('BulkUsersNotifyDialog: доступность Telegram', () => {
  it('блокирует отправку при выключенном модуле Telegram', async () => {
    features.telegram = false
    renderDialog()

    expect(screen.getByText('Модуль Telegram выключен')).toBeTruthy()
    expect(api.getAdminNotifySettings).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'Привет' } })
    expect((screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement).disabled).toBe(
      true,
    )
  })

  it('блокирует отправку без токена бота и ведёт в настройки бота', async () => {
    api.getAdminNotifySettings.mockResolvedValue({ bot_token_set: false })
    renderDialog()

    expect(await screen.findByText('Telegram-бот не настроен')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Бот и авторизация' }).getAttribute('href')).toBe(
      '/telegram?tab=bot',
    )
    fireEvent.change(screen.getByLabelText('Текст сообщения'), { target: { value: 'Привет' } })
    expect((screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement).disabled).toBe(
      true,
    )
  })
})
