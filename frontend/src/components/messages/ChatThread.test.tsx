// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatThread from './ChatThread'
import type { UserMessageItem } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
}))

const messagesApi = vi.hoisted(() => ({
  getMessageThreads: vi.fn(),
  getMessageUnreadCount: vi.fn(),
  getUserMessages: vi.fn(),
  markMessagesRead: vi.fn(async () => ({ marked: 0 })),
  sendUserMessage: vi.fn(),
  getMessageAttachment: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 21 } }) }))
vi.mock('@/api/messages', () => messagesApi)

class FakeIntersectionObserver {
  static instances: FakeIntersectionObserver[] = []
  callback: IntersectionObserverCallback

  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback
    FakeIntersectionObserver.instances.push(this)
  }

  observe() {}

  disconnect() {}

  trigger(isIntersecting = true) {
    this.callback(
      [{ isIntersecting } as IntersectionObserverEntry],
      this as unknown as IntersectionObserver,
    )
  }
}

function message(id: number, attachment: boolean): UserMessageItem {
  return {
    id,
    direction: 'in',
    admin_id: null,
    text: `сообщение ${id}`,
    created_at: '2026-12-12T00:00:00',
    read_by_admin_at: null,
    attachment_url: attachment ? `/messages/1/${id}/attachment` : null,
  } as UserMessageItem
}

const createdUrls: string[] = []
const revokedUrls: string[] = []

beforeEach(() => {
  Element.prototype.scrollIntoView = () => {}
  FakeIntersectionObserver.instances = []
  createdUrls.length = 0
  revokedUrls.length = 0
  messagesApi.getUserMessages.mockResolvedValue([message(1, true), message(2, true), message(3, false)])
  messagesApi.getMessageAttachment.mockReset()
  messagesApi.getMessageAttachment.mockResolvedValue(new Blob(['jpeg'], { type: 'image/jpeg' }))
  // jsdom не реализует object URL — подменяем счётчиками.
  ;(URL as unknown as { createObjectURL: unknown }).createObjectURL = () => {
    const url = `blob:${createdUrls.length + 1}`
    createdUrls.push(url)
    return url
  }
  ;(URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = (url: string) => {
    revokedUrls.push(url)
  }
  vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

describe('ChatThread вложения', () => {
  it('не качает фото до появления во вьюпорте или клика', async () => {
    render(<ChatThread userId={1} />)
    await flush()

    expect(await screen.findByText('сообщение 1')).toBeTruthy()
    expect(messagesApi.getMessageAttachment).not.toHaveBeenCalled()

    FakeIntersectionObserver.instances[0].trigger()
    await flush()
    expect(messagesApi.getMessageAttachment).toHaveBeenCalledTimes(1)
    expect(messagesApi.getMessageAttachment).toHaveBeenCalledWith(1, 1)

    fireEvent.click(screen.getByRole('button', { name: 'Показать фото' }))
    await flush()
    expect(messagesApi.getMessageAttachment).toHaveBeenCalledTimes(2)
    expect(messagesApi.getMessageAttachment).toHaveBeenLastCalledWith(1, 2)
  })

  it('освобождает object URL при размонтировании', async () => {
    const view = render(<ChatThread userId={1} />)
    await flush()
    expect(await screen.findByText('сообщение 1')).toBeTruthy()

    FakeIntersectionObserver.instances[0].trigger()
    await flush()
    expect(createdUrls).toHaveLength(1)

    view.unmount()
    expect(revokedUrls).toContain(createdUrls[0])
  })

  it('позволяет повторить загрузку фото после ошибки', async () => {
    messagesApi.getMessageAttachment.mockReset()
    messagesApi.getMessageAttachment.mockRejectedValueOnce(new Error('fail'))
    messagesApi.getMessageAttachment.mockResolvedValue(new Blob(['jpeg'], { type: 'image/jpeg' }))

    render(<ChatThread userId={1} />)
    await flush()

    FakeIntersectionObserver.instances[0].trigger()
    await flush()

    const retry = await screen.findByRole('button', { name: /Не удалось загрузить фото/ })
    fireEvent.click(retry)
    await flush()

    expect(await screen.findByRole('button', { name: 'Открыть фото' })).toBeTruthy()
  })
})

describe('ChatThread смена диалога', () => {
  it('очищает ленту при смене userId, не показывая сообщения предыдущего абонента', async () => {
    const second = deferred<UserMessageItem[]>()
    messagesApi.getUserMessages.mockReset()
    messagesApi.getUserMessages.mockResolvedValueOnce([message(1, false)])
    messagesApi.getUserMessages.mockReturnValueOnce(second.promise)

    const view = render(<ChatThread userId={1} />)
    await flush()
    expect(await screen.findByText('сообщение 1')).toBeTruthy()

    view.rerender(<ChatThread userId={2} />)
    await flush()

    expect(screen.queryByText('сообщение 1')).toBeNull()
    expect(screen.getByText('Загрузка…')).toBeTruthy()

    await act(async () => {
      second.resolve([message(5, false)])
    })
    expect(await screen.findByText('сообщение 5')).toBeTruthy()
  })
})

describe('ChatThread отметка прочитанного', () => {
  it('помечает прочитанными только загруженные сообщения', async () => {
    messagesApi.getUserMessages.mockResolvedValue([message(101, false), message(102, false)])
    messagesApi.markMessagesRead.mockClear()

    render(<ChatThread userId={1} />)
    await flush()

    expect(await screen.findByText('сообщение 101')).toBeTruthy()
    expect(messagesApi.markMessagesRead).toHaveBeenCalledWith(1, [101, 102])
  })
})

describe('ChatThread поле ответа', () => {
  it('многострочное: Shift+Enter не отправляет, Enter отправляет', async () => {
    messagesApi.sendUserMessage.mockReset()
    messagesApi.sendUserMessage.mockResolvedValue({
      message: message(9, false),
      delivered: true,
      warning: null,
    })

    render(<ChatThread userId={1} />)
    await flush()

    const field = screen.getByLabelText('Ответ абоненту')
    expect(field.tagName).toBe('TEXTAREA')

    fireEvent.change(field, { target: { value: 'первая\nвторая' } })
    fireEvent.keyDown(field, { key: 'Enter', shiftKey: true })
    expect(messagesApi.sendUserMessage).not.toHaveBeenCalled()

    fireEvent.keyDown(field, { key: 'Enter' })
    await flush()
    expect(messagesApi.sendUserMessage).toHaveBeenCalledWith(1, 'первая\nвторая', { key: expect.any(String) })
  })
})

describe('ChatThread защита от устаревших ответов', () => {
  it('сохраняет отправленное сообщение, если первичная загрузка ответила позже', async () => {
    const initial = deferred<UserMessageItem[]>()
    messagesApi.getUserMessages.mockReset()
    messagesApi.getUserMessages.mockReturnValueOnce(initial.promise)
    messagesApi.sendUserMessage.mockReset()
    messagesApi.sendUserMessage.mockResolvedValue({
      message: message(10, false),
      delivered: true,
      warning: null,
    })

    render(<ChatThread userId={1} />)
    await flush()

    fireEvent.change(screen.getByLabelText('Ответ абоненту'), { target: { value: 'новое' } })
    fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
    await flush()
    expect(screen.getByText('сообщение 10')).toBeTruthy()

    await act(async () => {
      initial.resolve([message(1, false)])
    })
    await flush()

    expect(screen.getByText('сообщение 1')).toBeTruthy()
    expect(screen.getByText('сообщение 10')).toBeTruthy()
  })

  it('сохраняет отправленное сообщение, если обновление ленты ответило позже', async () => {
    vi.useFakeTimers()
    try {
      const refresh = deferred<UserMessageItem[]>()
      messagesApi.getUserMessages.mockReset()
      messagesApi.getUserMessages.mockResolvedValueOnce([message(1, false)])
      messagesApi.getUserMessages.mockReturnValueOnce(refresh.promise)
      messagesApi.sendUserMessage.mockReset()
      messagesApi.sendUserMessage.mockResolvedValue({
        message: message(10, false),
        delivered: true,
        warning: null,
      })

      render(<ChatThread userId={1} />)
      await flush()
      expect(screen.getByText('сообщение 1')).toBeTruthy()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000)
      })
      await flush()

      fireEvent.change(screen.getByLabelText('Ответ абоненту'), { target: { value: 'новое' } })
      fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
      await flush()
      expect(screen.getByText('сообщение 10')).toBeTruthy()

      await act(async () => {
        refresh.resolve([message(1, false)])
      })
      await flush()

      expect(screen.getByText('сообщение 1')).toBeTruthy()
      expect(screen.getByText('сообщение 10')).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('ChatThread поле ответа', () => {
  it('лимит поля учитывает префикс Telegram, как бэкенд', async () => {
    render(<ChatThread userId={1} />)
    await flush()

    const field = screen.getByLabelText('Ответ абоненту') as HTMLTextAreaElement
    expect(field.maxLength).toBe(4096 - 'Сообщение от администратора:'.length - 1)
  })
})

it('повторяет ответ с исходным вложением и цитатой, затем очищает их для новой отправки', async () => {
  messagesApi.sendUserMessage.mockReset()
    .mockRejectedValueOnce(new Error())
    .mockResolvedValue({ message: message(8, false), delivered: true, warning: null })
  const { container } = render(<ChatThread userId={2} />)
  await flush()
  const file = new File(['report'], 'report.txt', { type: 'text/plain' })
  act(() => {
    fireEvent.click(container.querySelector('.case-reply')!)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
  })
  const field = screen.getByRole('textbox')
  for (const n of [1, 2]) {
    fireEvent.keyDown(field, { key: 'Enter' })
    await flush()
    expect(messagesApi.sendUserMessage).toHaveBeenNthCalledWith(n, 2, '', { file, reply_to_id: 1, key: expect.any(String) })
  }
  const key = messagesApi.sendUserMessage.mock.calls[0][2].key
  expect(messagesApi.sendUserMessage.mock.calls[1][2].key).toBe(key)
  fireEvent.change(field, { target: { value: 'next' } })
  fireEvent.keyDown(field, { key: 'Enter' })
  await flush()
  expect(messagesApi.sendUserMessage).toHaveBeenNthCalledWith(3, 2, 'next', { key: expect.any(String) })
  expect(messagesApi.sendUserMessage.mock.calls[2][2].key).not.toBe(key)
})

it('после обрыва сохраняет ключ при возврате в диалог, меняет его для нового ответа', async () => {
  messagesApi.sendUserMessage.mockReset().mockRejectedValueOnce(new Error())
    .mockResolvedValue({ message: message(8, false), delivered: false, warning: 'unknown' })
  const view = render(<ChatThread userId={30} />)
  await flush()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'same' } })
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' })
  await flush()
  expect(document.activeElement).toBe(screen.getByRole('textbox'))
  view.rerender(<ChatThread userId={31} />)
  await flush()
  expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('')
  view.rerender(<ChatThread userId={30} />)
  await flush()
  const field = screen.getByRole('textbox') as HTMLTextAreaElement
  expect(field.value).toBe('same')
  fireEvent.keyDown(field, { key: 'Enter' })
  await flush()
  expect(field.value).toBe('')
  expect(screen.getByRole('status')).toBeTruthy()
  fireEvent.change(field, { target: { value: 'same' } })
  fireEvent.keyDown(field, { key: 'Enter' })
  await flush()
  const [first, retry, next] = messagesApi.sendUserMessage.mock.calls.map((call) => call[2].key)
  expect(retry).toBe(first)
  expect(next).not.toBe(first)
})
