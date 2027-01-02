// @vitest-environment jsdom
import { useEffect, useRef } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessagesPage from '@/pages/MessagesPage'
import type { MessageThread } from '@/types'

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn<
    (params?: {
      q?: string
      unread?: boolean
      limit?: number
      offset?: number
      beforeLastMessageId?: number
    }) => Promise<MessageThread[]>
  >(),
  markMessagesRead: vi.fn(async () => undefined),
}))

const chat = vi.hoisted(() => ({
  mounts: 0,
  readMode: 'none' as 'none' | 'immediate' | 'delayed',
}))

vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/components/messages/ChatThread', () => {
  function ChatThreadMock({ userId, onRead }: { userId: number; onRead?: () => void }) {
    const fired = useRef(false)
    useEffect(() => {
      chat.mounts += 1
    }, [])
    useEffect(() => {
      if (!onRead || chat.readMode === 'none') return
      if (chat.readMode === 'delayed') {
        if (fired.current) return
        fired.current = true
        const timer = window.setTimeout(onRead, 10)
        return () => window.clearTimeout(timer)
      }
      onRead()
    }, [onRead])
    return <div>chat-{userId}</div>
  }
  return { default: ChatThreadMock }
})

function thread(id: number, patch: Partial<MessageThread> = {}): MessageThread {
  return {
    user_id: id,
    username: `user-${id}`,
    unread_count: 0,
    last_at: '2026-12-12T00:00:00',
    last_text: 'привет',
    last_direction: 'in',
    last_message_id: id,
    ...patch,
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

function renderPage(path = '/messages') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <MessagesPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  messagesApi.getMessageThreads.mockReset()
  messagesApi.markMessagesRead.mockReset().mockResolvedValue(undefined)
  chat.mounts = 0
  chat.readMode = 'none'
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('MessagesPage: список диалогов не обрезан молча', () => {
  beforeEach(() => {
    chat.readMode = 'immediate'
  })

  it('просит страницу с limit и догружает следующую по кнопке', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => thread(index + 1))
    messagesApi.getMessageThreads.mockResolvedValueOnce(firstPage).mockResolvedValueOnce([thread(51)])

    renderPage()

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

    renderPage()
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

    renderPage()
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

    const silentCall = messagesApi.getMessageThreads.mock.calls[5]?.[0]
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
      .mockImplementationOnce(async (params) => all.slice(0, params?.limit ?? 50))

    renderPage()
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

describe('MessagesPage поиск по диалогам', () => {
  it('набор текста дебаунсится в один запрос, ответ устаревшего запроса не применяется', async () => {
    const initial = deferred<MessageThread[]>()
    const debounced = deferred<MessageThread[]>()
    messagesApi.getMessageThreads
      .mockReturnValueOnce(initial.promise)
      .mockReturnValueOnce(debounced.promise)
      .mockResolvedValue([thread(2, { username: 'extra' })])

    const view = renderPage()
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

    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(2), {
      timeout: 2000,
    })
    await act(async () => {
      debounced.resolve([thread(2, { username: 'ivan-user' })])
    })
    await screen.findByText('ivan-user')

    await act(async () => {
      initial.resolve([thread(1, { username: 'old-user', last_message_id: 1 })])
    })

    expect(screen.queryByText('old-user')).toBeNull()
    expect(screen.getByText('ivan-user')).toBeTruthy()
  })
})

describe('MessagesPage: состояния списка', () => {
  it('показывает ошибку с повтором вместо пустого списка', async () => {
    messagesApi.getMessageThreads
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce([thread(1)])

    renderPage()

    expect(await screen.findByText('Не удалось загрузить диалоги')).toBeTruthy()
    expect(screen.queryByText(/Диалогов пока нет/)).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('user-1')).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить диалоги')).toBeNull()
  })

  it('пустой результат поиска отличается от пустого списка и сбрасывается', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([])

    renderPage()

    expect(await screen.findByText(/Диалогов пока нет/)).toBeTruthy()

    fireEvent.change(screen.getByPlaceholderText(/Поиск по логину/), {
      target: { value: 'zzz' },
    })

    expect(await screen.findByText('Ничего не найдено')).toBeTruthy()
    expect(screen.queryByText(/Диалогов пока нет/)).toBeNull()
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
    expect(await screen.findByText(/Диалогов пока нет/)).toBeTruthy()
  })

  it('поиск не показывает «Загрузка…» поверх старого списка', async () => {
    messagesApi.getMessageThreads
      .mockResolvedValueOnce([thread(1)])
      .mockReturnValueOnce(new Promise<MessageThread[]>(() => {}))

    renderPage()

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
  it('открывает прямую ссылку за первой страницей по курсору, не заменяя список', async () => {
    const rows = Array.from({ length: 50 }, (_, index) => thread(400 - index))
    messagesApi.getMessageThreads.mockResolvedValueOnce(rows).mockResolvedValueOnce([thread(2)])
    renderPage('/messages?user=2')
    expect(await screen.findByText('chat-2')).toBeTruthy()
    expect(messagesApi.getMessageThreads).toHaveBeenCalledWith(
      expect.objectContaining({ beforeLastMessageId: 351 }),
    )
    expect(screen.getByText('user-400')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'user-2' }).getAttribute('href')).toBe('/users/2')
  })

  it('на устаревшую ссылку ?user= отвечает «Диалог не найден» с возвратом к списку', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([thread(1)])

    renderPage('/messages?user=999')

    expect(await screen.findByText('Диалог не найден')).toBeTruthy()
    expect(screen.queryByText('chat-999')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'К списку диалогов' }))

    expect(await screen.findByText('user-1')).toBeTruthy()
    expect(screen.queryByText('Диалог не найден')).toBeNull()
  })

  it('переключение диалога перемонтирует ленту под выбранного абонента', async () => {
    messagesApi.getMessageThreads.mockResolvedValue([thread(1), thread(2)])

    renderPage()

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

    renderPage()

    await screen.findByText(/Диалогов пока нет/)
    const filter = screen.getByRole('button', { name: 'Непрочитанные' })
    expect(filter.getAttribute('aria-pressed')).toBe('false')

    fireEvent.click(filter)
    expect(filter.getAttribute('aria-pressed')).toBe('true')
  })
})

describe('MessagesPage: открытый диалог при фильтре «Непрочитанные»', () => {
  it('прочитанный диалог не исчезает из открытой панели', async () => {
    chat.readMode = 'delayed'
    messagesApi.getMessageThreads
      .mockResolvedValueOnce([thread(1, { unread_count: 1 })])
      .mockResolvedValue([])

    renderPage('/messages?user=1')

    await screen.findByText('chat-1')
    await waitFor(() => expect(messagesApi.getMessageThreads).toHaveBeenCalledTimes(2))

    expect(screen.getByText('user-1')).toBeTruthy()
    expect(screen.getByText('chat-1')).toBeTruthy()
    expect(screen.getByLabelText('Назад к списку диалогов')).toBeTruthy()
  })
})
