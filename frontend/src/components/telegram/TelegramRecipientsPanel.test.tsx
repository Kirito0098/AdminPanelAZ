// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramRecipientsPanel from './TelegramRecipientsPanel'
import type { TelegramLinkedUser } from '@/types'

const admins: TelegramLinkedUser[] = [{ id: 1, username: 'root', role: 'admin', telegram_id: '1001' }]

afterEach(cleanup)

function renderPanel(overrides: {
  chatIds?: string[]
  onChatIdsChange?: (ids: string[]) => void
  notifyRecipientIds?: number[]
  onNotifyRecipientIdsChange?: (ids: number[]) => void
  recipientsAll?: boolean
  onRecipientsAllChange?: (all: boolean) => void
  admins?: typeof admins
  linkedUsersError?: string | null
  onRetryLinkedUsers?: () => void
}) {
  const onChatIdsChange = overrides.onChatIdsChange ?? vi.fn()
  render(
    <MemoryRouter>
      <TelegramRecipientsPanel
        admins={overrides.admins ?? admins}
        notifyRecipientIds={overrides.notifyRecipientIds ?? []}
        onNotifyRecipientIdsChange={overrides.onNotifyRecipientIdsChange ?? vi.fn()}
        onRecipientsAllChange={overrides.onRecipientsAllChange ?? vi.fn()}
        recipientsAll={overrides.recipientsAll ?? false}
        chatIds={overrides.chatIds ?? []}
        onChatIdsChange={onChatIdsChange}
        linkedUsersError={overrides.linkedUsersError}
        onRetryLinkedUsers={overrides.onRetryLinkedUsers}
      />
    </MemoryRouter>,
  )
  return onChatIdsChange
}

describe('TelegramRecipientsPanel: устаревшие получатели', () => {
  it('не считает отвязанные ID и даёт сбросить выбор', () => {
    const onNotifyRecipientIdsChange = vi.fn()
    renderPanel({ notifyRecipientIds: [99], onNotifyRecipientIdsChange })

    expect(screen.getByText('Выбранные получатели отвязаны от Telegram')).toBeTruthy()
    expect(screen.queryByText('99')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Сбросить выбор' }))
    expect(onNotifyRecipientIdsChange).toHaveBeenCalledWith([])
  })
})

describe('TelegramRecipientsPanel: поле Chat ID через запятую', () => {
  it('запятая остаётся в поле, а при уходе из поля список коммитится', () => {
    const onChatIdsChange = renderPanel({})
    const input = screen.getByLabelText(/Группа или канал для бэкапов/i) as HTMLInputElement

    fireEvent.change(input, { target: { value: '-1001234,' } })
    expect(input.value).toBe('-1001234,')

    fireEvent.blur(input)
    expect(onChatIdsChange).toHaveBeenCalledWith(['-1001234'])
  })

  it('Enter коммитит вставленный список из двух ID', () => {
    const onChatIdsChange = renderPanel({})
    const input = screen.getByLabelText(/Группа или канал для бэкапов/i) as HTMLInputElement

    fireEvent.change(input, { target: { value: '-1001234, -1005678' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(onChatIdsChange).toHaveBeenCalledWith(['-1001234', '-1005678'])
  })

  it('пустой список при серверной семантике «все» объясняет, кто получит уведомления', () => {
    renderPanel({ recipientsAll: true })
    expect(screen.getByText(/уходят всем привязанным администраторам/i)).toBeTruthy()
  })

  it('устаревшие ID в списке получателей можно сбросить', () => {
    const onNotifyRecipientIdsChange = vi.fn()
    renderPanel({
      notifyRecipientIds: [99],
      onNotifyRecipientIdsChange,
      recipientsAll: false,
    })

    fireEvent.click(screen.getByRole('button', { name: 'Сбросить' }))
    expect(onNotifyRecipientIdsChange).toHaveBeenCalledWith([])
  })
})

describe('TelegramRecipientsPanel: ошибка загрузки администраторов', () => {
  it('без админов при ошибке показывает ошибку и повтор, а не «нет администраторов»', () => {
    const onRetry = vi.fn()
    renderPanel({
      admins: [],
      linkedUsersError: 'Ошибка списка',
      onRetryLinkedUsers: onRetry,
    })

    expect(screen.getByText('Не удалось загрузить администраторов')).toBeTruthy()
    expect(screen.queryByText('Нет администраторов с Telegram ID')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
  })
})
