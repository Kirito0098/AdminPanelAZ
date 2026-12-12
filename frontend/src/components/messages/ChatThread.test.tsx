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
})
