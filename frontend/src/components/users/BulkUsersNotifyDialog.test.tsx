// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import BulkUsersNotifyDialog from './BulkUsersNotifyDialog'
import type { User } from '@/types'

vi.mock('@/api/client', () => ({
  ApiError: class ApiError extends Error {},
}))
vi.mock('@/api/users', () => ({ startBulkNotify: vi.fn() }))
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

afterEach(cleanup)

describe('BulkUsersNotifyDialog: область рассылки названа явно', () => {
  it('без выбора подставляет весь фильтр и показывает получателей', () => {
    render(
      <BulkUsersNotifyDialog
        open
        onOpenChange={() => {}}
        users={users}
        selectedIds={[]}
        onStarted={() => {}}
      />,
    )

    const filterScope = screen.getByRole('radio', { name: 'Всем в фильтре (3)' }) as HTMLInputElement
    expect(filterScope.checked).toBe(true)
    expect((screen.getByRole('radio', { name: 'Выбранные (0)' }) as HTMLInputElement).disabled).toBe(
      true,
    )
    expect(screen.getByText(/alpha, beta, gamma/)).toBeTruthy()
  })

  it('с выбором начинает с выбранных и переключается на фильтр', () => {
    render(
      <BulkUsersNotifyDialog
        open
        onOpenChange={() => {}}
        users={users}
        selectedIds={[2]}
        onStarted={() => {}}
      />,
    )

    const selectedScope = screen.getByRole('radio', {
      name: 'Выбранные (1)',
    }) as HTMLInputElement
    expect(selectedScope.checked).toBe(true)
    expect(screen.getByText(/beta/)).toBeTruthy()
    expect(screen.queryByText(/alpha/)).toBeNull()

    fireEvent.click(screen.getByRole('radio', { name: 'Всем в фильтре (3)' }))

    expect(screen.getByText(/alpha, beta, gamma/)).toBeTruthy()
  })
})
