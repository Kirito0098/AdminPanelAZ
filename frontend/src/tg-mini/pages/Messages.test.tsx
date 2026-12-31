// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import Messages from '@/tg-mini/pages/Messages'

const feed = [
  {
    id: 2,
    direction: 'out' as const,
    admin_id: 1,
    text: 'ответ администратора',
    created_at: '2026-12-12T10:01:00',
    read_by_admin_at: null,
    read_by_user_at: null,
    attachment_url: null,
  },
]

const api = vi.hoisted(() => ({
  getTgMeMessages: vi.fn(),
  getTgMessageLimits: vi.fn(async () => ({
    message_max_len: 1000,
    admin_reply_prefix: 'x',
    admin_reply_max_len: 900,
  })),
  markTgMeMessagesRead: vi.fn(async () => ({ marked: 1 })),
  sendTgMeMessage: vi.fn(),
  getTgMessageThreads: vi.fn(async () => []),
  getTgMessageThread: vi.fn(async () => []),
  sendTgMessageThread: vi.fn(),
}))

vi.mock('@/tg-mini/api', () => api)
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({ isAdmin: auth.isAdmin }),
}))

Element.prototype.scrollIntoView = () => {}

async function flush() {
  await act(async () => {
    await Promise.resolve()
  })
}

const auth = vi.hoisted(() => ({ isAdmin: false }))

beforeEach(() => {
  vi.useFakeTimers()
  auth.isAdmin = false
  api.getTgMeMessages.mockClear()
  api.getTgMeMessages.mockResolvedValue(feed)
  api.markTgMeMessagesRead.mockClear()
})

afterEach(() => {
  vi.restoreAllMocks()
  cleanup()
  vi.useRealTimers()
})

describe('Admin chat error state', () => {
  it('shows a retry and no empty state when the thread list fails', async () => {
    vi.useRealTimers()
    auth.isAdmin = true
    api.getTgMessageThreads.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<Messages />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет диалогов')).toBeNull()
  })
})

describe('Subscriber chat limits', () => {
  it('takes the input limit from the API', async () => {
    render(<Messages />)
    await flush()
    const input = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(input.maxLength).toBe(1000)
  })

  it('keeps the fallback limit when the endpoint is missing', async () => {
    api.getTgMessageLimits.mockRejectedValueOnce(new ApiError('Not Found', 404))
    render(<Messages />)
    await flush()
    const input = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(input.maxLength).toBe(4096)
  })
})

describe('Subscriber chat polling', () => {
  it('marks messages read once when the feed changes, not on every poll tick', async () => {
    api.getTgMeMessages.mockResolvedValue([{ ...feed[0], id: 1, text: 'older' }, ...feed])
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      return new DOMRect(0, this.getAttribute('data-message') === '1' ? -120 : 0, 320, 100)
    })
    render(<Messages />)
    await flush()
    expect(api.markTgMeMessagesRead).toHaveBeenCalledWith([2])
    expect(screen.getByText('ответ администратора')).toBeTruthy()
    expect(api.markTgMeMessagesRead).toHaveBeenCalledTimes(1)

    await act(async () => {
      vi.advanceTimersByTime(7_000)
      await Promise.resolve()
    })
    await act(async () => {
      vi.advanceTimersByTime(7_000)
      await Promise.resolve()
    })

    expect(api.getTgMeMessages).toHaveBeenCalledTimes(3)
    expect(api.markTgMeMessagesRead).toHaveBeenCalledTimes(1)
  })
})
