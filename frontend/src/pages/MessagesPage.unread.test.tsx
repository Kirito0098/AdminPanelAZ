// @vitest-environment jsdom
import { useEffect, useRef } from 'react'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<() => Promise<MessageThread[]>>(),
  markMessagesRead: vi.fn(async () => undefined),
}))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/components/messages/ChatThread', () => {
  function ChatThreadMock({ userId, onRead }: { userId: number; onRead: () => void }) {
    const fired = useRef(false)
    useEffect(() => {
      if (fired.current) return
      fired.current = true
      // Реальный ChatThread зовёт onRead после markMessagesRead — то есть после
      // того, как список успел прийти.
      const timer = window.setTimeout(onRead, 10)
      return () => window.clearTimeout(timer)
    }, [onRead])
    return <div>chat-{userId}</div>
  }
  return { default: ChatThreadMock }
})

const thread: MessageThread = {
  user_id: 1,
  username: 'user-1',
  unread_count: 1,
  last_at: '2026-12-12T00:00:00',
  last_text: 'привет',
  last_direction: 'in',
  last_message_id: 1,
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
  messagesApi.markMessagesRead.mockClear()
})

afterEach(cleanup)

describe('MessagesPage: открытый диалог при фильтре «Непрочитанные»', () => {
  it('прочитанный диалог не исчезает из открытой панели', async () => {
    messagesApi.getMessageThreads
      .mockResolvedValueOnce([thread])
      .mockResolvedValue([])

    render(
      <MemoryRouter initialEntries={['/messages?user=1']}>
        <MessagesPage />
      </MemoryRouter>,
    )

    await screen.findByText('chat-1')
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(2))

    expect(screen.getByText('user-1')).toBeTruthy()
    expect(screen.getByText('chat-1')).toBeTruthy()
    expect(screen.getByLabelText('Назад к списку диалогов')).toBeTruthy()
  })
})
