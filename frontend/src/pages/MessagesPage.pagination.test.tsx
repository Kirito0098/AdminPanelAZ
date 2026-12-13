// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<() => Promise<MessageThread[]>>(),
  markMessagesRead: vi.fn(async () => undefined),
}))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/components/messages/ChatThread', () => ({ default: () => null }))

function thread(index: number): MessageThread {
  return {
    user_id: index,
    username: `user-${index}`,
    unread_count: 0,
    last_at: '2026-12-12T00:00:00',
    last_text: 'привет',
    last_direction: 'in',
  }
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
})

afterEach(cleanup)

describe('MessagesPage: список диалогов не обрезан молча', () => {
  it('просит страницу с limit и догружает следующую по кнопке', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => thread(index + 1))
    messagesApi.getMessageThreads.mockResolvedValueOnce(firstPage).mockResolvedValueOnce([thread(51)])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    await screen.findByText('user-1')
    expect(messagesApi.getMessageThreads).toHaveBeenCalledWith(
      expect.objectContaining({ limit: 50, offset: 0 }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Показать ещё' }))

    await screen.findByText('user-51')
    await waitFor(() =>
      expect(messagesApi.getMessageThreads).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 50, offset: 50 }),
      ),
    )
    expect(screen.queryByRole('button', { name: 'Показать ещё' })).toBeNull()
  })
})
