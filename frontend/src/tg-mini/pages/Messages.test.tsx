// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import Messages from '@/tg-mini/pages/Messages'
import { ChatDrafts } from '@/tg-mini/context/ChatDrafts'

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
  getTgMessageThreads: vi.fn<() => Promise<unknown[]>>(async () => []),
  getTgMessageThread: vi.fn<() => Promise<unknown[]>>(async () => []),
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
  it('reuses a lost reply key after reopening and rotates it on edits and quote changes', async () => {
    auth.isAdmin = true
    api.getTgMessageThreads.mockResolvedValue([{ username: 'test-recipient', user_id: 17, last_at: feed[0].created_at }])
    api.getTgMessageThread.mockResolvedValue(feed)
    api.sendTgMessageThread.mockRejectedValue(new ApiError('offline', 0))
    const view = render(<Messages />, { wrapper: ChatDrafts })
    async function openThread() {
      await flush()
      fireEvent.click(screen.getByText('test-recipient'))
      await flush()
    }
    async function submit() {
      fireEvent.submit(screen.getByRole('textbox').closest('form')!)
      await flush()
      return api.sendTgMessageThread.mock.lastCall!
    }
    await openThread()
    fireEvent.click(screen.getByRole('button', { pressed: false }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'answer' } })
    const first = await submit()
    expect(first).toEqual([17, 'answer', expect.stringMatching(/^[a-zA-Z0-9._:-]{1,128}$/), 2])
    view.rerender(<div />)
    view.rerender(<Messages />)
    await openThread()
    expect(await submit()).toEqual(first)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'edited' } })
    const edited = await submit()
    expect(edited[2]).not.toBe(first[2])
    fireEvent.click(view.container.querySelector('.mini-chat-quote + button')!)
    api.sendTgMessageThread.mockResolvedValueOnce({ delivered: true })
    const unquoted = await submit()
    expect(unquoted).toEqual([17, 'edited', expect.not.stringMatching(edited[2]), undefined])
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('')
  })

  it('shows a retry and no empty state when the thread list fails', async () => {
    vi.useRealTimers()
    auth.isAdmin = true
    api.getTgMessageThreads.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<Messages />, { wrapper: ChatDrafts })

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет диалогов')).toBeNull()
  })
})

describe('Subscriber chat limits', () => {
  it('takes the input limit from the API', async () => {
    render(<Messages />, { wrapper: ChatDrafts })
    await flush()
    const input = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(input.maxLength).toBe(1000)
  })

  it('keeps the fallback limit when the endpoint is missing', async () => {
    api.getTgMessageLimits.mockRejectedValueOnce(new ApiError('Not Found', 404))
    render(<Messages />, { wrapper: ChatDrafts })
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
    render(<Messages />, { wrapper: ChatDrafts })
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

it('preserves a newer subscriber draft across tab changes and a late send', async () => {
  let finish!: () => void
  api.sendTgMeMessage.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve }))
  const view = render(<Messages />, { wrapper: ChatDrafts })
  await flush()
  const input = screen.getByRole('textbox')
  fireEvent.change(input, { target: { value: 'first' } })
  fireEvent.submit(input.closest('form')!)
  expect(api.sendTgMeMessage).toHaveBeenCalledWith('first')
  view.rerender(<div />)
  view.rerender(<Messages />)
  await flush()
  expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('first')
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'second' } })
  await act(async () => finish())
  expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('second')
})
