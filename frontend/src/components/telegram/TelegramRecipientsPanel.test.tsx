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
  recipientsAll?: boolean
}) {
  const onChatIdsChange = overrides.onChatIdsChange ?? vi.fn()
  render(
    <MemoryRouter>
      <TelegramRecipientsPanel
        admins={admins}
        notifyRecipientIds={[]}
        onNotifyRecipientIdsChange={vi.fn()}
        recipientsAll={overrides.recipientsAll ?? false}
        chatIds={overrides.chatIds ?? []}
        onChatIdsChange={onChatIdsChange}
      />
    </MemoryRouter>,
  )
  return onChatIdsChange
}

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
})
