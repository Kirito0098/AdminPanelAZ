// @vitest-environment jsdom
import { useEffect } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<() => Promise<MessageThread[]>>(),
  markMessagesRead: vi.fn(async () => undefined),
}))

const chat = vi.hoisted(() => ({ mounts: 0 }))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/components/messages/ChatThread', () => {
  function ChatThreadMock({ userId }: { userId: number }) {
    useEffect(() => {
      chat.mounts += 1
    }, [])
    return <div>chat-{userId}</div>
  }
  return { default: ChatThreadMock }
})

function thread(id: number, direction: 'in' | 'out' = 'in'): MessageThread {
  return {
    user_id: id,
    username: `user-${id}`,
    unread_count: 0,
    last_at: '2026-12-12T00:00:00',
    last_text: 'привет',
    last_direction: direction,
    last_message_id: id,
  }
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
  chat.mounts = 0
})

afterEach(cleanup)

describe('MessagesPage: состояния списка', () => {
  it('показывает ошибку с повтором вместо пустого списка', async () => {
    messagesApi.getMessageThreads
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce([thread(1)])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Не удалось загрузить диалоги')).toBeTruthy()
    expect(screen.queryByText('Диалогов пока нет.')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('user-1')).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить диалоги')).toBeNull()
  })

  it('пустой результат поиска отличается от пустого списка и сбрасывается', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Диалогов пока нет.')).toBeTruthy()

    fireEvent.change(screen.getByPlaceholderText(/Поиск по логину/), {
      target: { value: 'zzz' },
    })

    expect(await screen.findByText('Ничего не найдено')).toBeTruthy()
    expect(screen.queryByText('Диалогов пока нет.')).toBeNull()
    await waitFor(() =>
      expect(messagesApi.getMessageThreads).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: 'zzz' }),
      ),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Сбросить фильтр' }))

    await waitFor(() =>
      expect(messagesApi.getMessageThreads).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: undefined }),
      ),
    )
    expect(await screen.findByText('Диалогов пока нет.')).toBeTruthy()
  })

  it('поиск не показывает «Загрузка…» поверх старого списка', async () => {
    messagesApi.getMessageThreads
      .mockResolvedValueOnce([thread(1)])
      .mockReturnValueOnce(new Promise<MessageThread[]>(() => {}))

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('user-1')).toBeTruthy()

    fireEvent.change(screen.getByPlaceholderText(/Поиск по логину/), {
      target: { value: 'x' },
    })

    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(2))
    expect(screen.getByText('user-1')).toBeTruthy()
    expect(screen.queryByText('Загрузка…')).toBeNull()
    expect(screen.queryByLabelText('Загрузка диалогов')).toBeNull()
  })
})

describe('MessagesPage: выбранный диалог', () => {
  it('на устаревшую ссылку ?user= отвечает «Диалог не найден» с возвратом к списку', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([thread(1)])

    render(
      <MemoryRouter initialEntries={['/messages?user=999']}>
        <MessagesPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Диалог не найден')).toBeTruthy()
    expect(screen.queryByText('chat-999')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'К списку диалогов' }))

    expect(await screen.findByText('user-1')).toBeTruthy()
    expect(screen.queryByText('Диалог не найден')).toBeNull()
  })

  it('переключение диалога перемонтирует ленту под выбранного абонента', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([thread(1), thread(2)])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    fireEvent.click((await screen.findByText('user-1')).closest('button') as HTMLButtonElement)
    expect(await screen.findByText('chat-1')).toBeTruthy()

    fireEvent.click(screen.getByText('user-2').closest('button') as HTMLButtonElement)
    expect(await screen.findByText('chat-2')).toBeTruthy()
    expect(chat.mounts).toBe(2)
  })
})

describe('MessagesPage: фильтр «Непрочитанные»', () => {
  it('объявляет состояние через aria-pressed', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([])

    render(
      <MemoryRouter>
        <MessagesPage />
      </MemoryRouter>,
    )

    await screen.findByText('Диалогов пока нет.')
    const filter = screen.getByRole('button', { name: 'Непрочитанные' })
    expect(filter.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(filter)
    expect(filter.getAttribute('aria-pressed')).toBe('true')
  })
})
