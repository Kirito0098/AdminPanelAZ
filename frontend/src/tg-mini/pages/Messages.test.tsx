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
  api.getTgMeMessages.mockResolvedValue(feed)
  api.markTgMeMessagesRead.mockClear()
})

afterEach(() => {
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

describe('Subscriber chat polling', () => {
  it('marks messages read once when the feed changes, not on every poll tick', async () => {
    render(<Messages />)
    await flush()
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
