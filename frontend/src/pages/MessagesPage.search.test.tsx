// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<() => Promise<unknown>>(),
  markMessagesRead: vi.fn(async () => undefined),
}))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/components/messages/ChatThread', () => ({ default: () => null }))

function thread(username: string): MessageThread {
  return {
    user_id: username === 'old-user' ? 1 : 2,
    username,
    unread_count: 0,
    last_at: '2026-12-12T00:00:00',
    last_text: 'привет',
    last_direction: 'in',
    last_message_id: username === 'old-user' ? 1 : 2,
  } as unknown as MessageThread
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
})

afterEach(cleanup)

describe('MessagesPage поиск по диалогам', () => {
  it('набор текста дебаунсится в один запрос, ответ устаревшего запроса не применяется', async () => {
    const initial = deferred<MessageThread[]>()
    const debounced = deferred<MessageThread[]>()
    messagesApi.getMessageThreads
      .mockReturnValueOnce(initial.promise)
      .mockReturnValueOnce(debounced.promise)
      .mockResolvedValue([thread('extra')])

    const view = render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(1))

    const input = screen.getByPlaceholderText(/Поиск по логину/)
    fireEvent.change(input, { target: { value: 'i' } })
    fireEvent.change(input, { target: { value: 'iv' } })
    fireEvent.change(input, { target: { value: 'ivan' } })
    view.rerender(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    // Один дебаунснутый запрос на «ivan», а не по запросу на каждое нажатие.
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(2), {
      timeout: 2000,
    })
    await act(async () => {
      debounced.resolve([thread('ivan-user')])
    })
    await screen.findByText('ivan-user')

    // Первый ответ без фильтра догоняет отфильтрованный список.
    await act(async () => {
      initial.resolve([thread('old-user')])
    })

    expect(screen.queryByText('old-user')).toBeNull()
    expect(screen.getByText('ivan-user')).toBeTruthy()
  })
})
