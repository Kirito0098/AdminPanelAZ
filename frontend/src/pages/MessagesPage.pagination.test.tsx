// @vitest-environment jsdom
import { useEffect } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<
    (params: {
      q?: string
      unread?: boolean
      limit?: number
      offset?: number
      beforeLastMessageId?: number
    }) => Promise<MessageThread[]>
  >(),
  markMessagesRead: vi.fn(async () => undefined),
}))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/components/messages/ChatThread', () => {
  function ChatThreadMock({ userId, onRead }: { userId: number; onRead?: () => void }) {
    useEffect(() => {
      onRead?.()
    }, [onRead])
    return <div>chat-{userId}</div>
  }
  return { default: ChatThreadMock }
})

function thread(index: number): MessageThread {
  return {
    user_id: index,
    username: `user-${index}`,
    unread_count: 0,
    last_at: '2026-12-12T00:00:00',
    last_text: 'привет',
    last_direction: 'in',
    last_message_id: index,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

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
        expect.objectContaining({ limit: 50, beforeLastMessageId: 50 }),
      ),
    )
    expect(screen.queryByRole('button', { name: 'Показать ещё' })).toBeNull()
  })

  it('сбрасывает загрузку догрузки, если список обновился другим запросом', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => thread(index + 1))
    const pendingMore = deferred<MessageThread[]>()
    messagesApi.getMessageThreads
      .mockResolvedValueOnce(firstPage)
      .mockReturnValueOnce(pendingMore.promise)
      .mockResolvedValueOnce(firstPage)

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )
    await screen.findByText('user-1')

    fireEvent.click(screen.getByRole('button', { name: 'Показать ещё' }))
    await flush()
    expect(screen.getByRole('button', { name: 'Загрузка…' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Непрочитанные' }))
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(3))

    const more = await screen.findByRole('button', { name: 'Показать ещё' })
    expect((more as HTMLButtonElement).disabled).toBe(false)
  })

  it('тихий опрос не запрашивает limit больше 200 после догрузки', async () => {
    vi.useFakeTimers()
    const pages = Array.from({ length: 5 }, (_, page) =>
      Array.from({ length: 50 }, (_, index) => thread(page * 50 + index + 1)),
    )
    pages.forEach((page) => {
      messagesApi.getMessageThreads.mockResolvedValueOnce(page)
    })
    messagesApi.getMessageThreads.mockResolvedValue(pages[0])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )
    await flush()

    for (let page = 1; page < 5; page += 1) {
      fireEvent.click(screen.getByRole('button', { name: 'Показать ещё' }))
      await flush()
      expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(page + 1)
    }
    expect(screen.getByText('user-250')).toBeTruthy()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    await flush()

    const silentCall = messagesApi.getMessageThreads.mock.calls[5]?.[0] as
      | { limit?: number }
      | undefined
    expect(silentCall).toBeDefined()
    expect(silentCall?.limit).toBeLessThanOrEqual(200)
  })

  it('обновление после прочтения сохраняет уже догруженные диалоги', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => thread(index + 1))
    const secondPage = Array.from({ length: 50 }, (_, index) => thread(index + 51))
    const all = [...firstPage, ...secondPage]
    messagesApi.getMessageThreads
      .mockResolvedValueOnce(firstPage)
      .mockResolvedValueOnce(secondPage)
      .mockImplementationOnce(async (params) => all.slice(0, params.limit ?? 50))

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )
    await screen.findByText('user-1')
    fireEvent.click(screen.getByRole('button', { name: 'Показать ещё' }))
    await screen.findByText('user-100')

    fireEvent.click(screen.getByText('user-1').closest('button') as HTMLButtonElement)
    await screen.findByText('chat-1')
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(3))
    await waitFor(() =>
      expect(messagesApi.getMessageThreads).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 100, offset: 0 }),
      ),
    )
    expect(await screen.findByText('user-100')).toBeTruthy()
  })
})
