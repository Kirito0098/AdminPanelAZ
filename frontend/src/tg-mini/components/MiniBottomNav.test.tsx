// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MiniBottomNav from '@/tg-mini/components/MiniBottomNav'

const api = vi.hoisted(() => ({
  getRequestsCount: vi.fn(async () => 3),
  getTgMeMessagesUnread: vi.fn(async () => ({ count: 1 })),
  getTgMessagesUnreadTotal: vi.fn(async () => ({ count: 2 })),
}))

vi.mock('@/api/users', () => ({ getRequestsCount: api.getRequestsCount }))
vi.mock('@/tg-mini/api', () => ({
  getTgMeMessagesUnread: api.getTgMeMessagesUnread,
  getTgMessagesUnreadTotal: api.getTgMessagesUnreadTotal,
}))

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
}

function NavProbe() {
  const navigate = useNavigate()
  return (
    <button type="button" onClick={() => navigate('/requests')}>
      go-requests
    </button>
  )
}

function renderNav() {
  return render(
    <MemoryRouter initialEntries={['/clients']}>
      <MiniBottomNav isAdmin features={{ user_messaging: true, user_provisioning: true }} />
      <NavProbe />
    </MemoryRouter>,
  )
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
  })
}

async function advance(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms)
    await Promise.resolve()
  })
}

beforeEach(() => {
  vi.useFakeTimers()
  api.getRequestsCount.mockClear()
  api.getTgMeMessagesUnread.mockClear()
  api.getTgMessagesUnreadTotal.mockClear()
  setHidden(false)
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  setHidden(false)
})

describe('MiniBottomNav counters', () => {
  it('does not poll either counter while the document is hidden', async () => {
    setHidden(true)

    renderNav()
    await flush()
    await advance(120_000)

    expect(api.getRequestsCount).not.toHaveBeenCalled()
    expect(api.getTgMessagesUnreadTotal).not.toHaveBeenCalled()
    expect(api.getTgMeMessagesUnread).not.toHaveBeenCalled()
  })

  it('refreshes immediately on navigation and then on the visible interval', async () => {
    renderNav()
    await flush()
    expect(api.getRequestsCount).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByText('go-requests'))
    await flush()
    expect(api.getRequestsCount).toHaveBeenCalledTimes(2)

    await advance(1_000)
    expect(api.getRequestsCount).toHaveBeenCalledTimes(2)

    await advance(59_000)
    expect(api.getRequestsCount).toHaveBeenCalledTimes(3)
  })

  it('does not poll unread messages when the chat feature is off', async () => {
    render(
      <MemoryRouter initialEntries={['/clients']}>
        <MiniBottomNav isAdmin features={{}} />
      </MemoryRouter>,
    )
    await flush()
    await advance(120_000)

    expect(api.getTgMessagesUnreadTotal).not.toHaveBeenCalled()
    expect(api.getRequestsCount).not.toHaveBeenCalled()
  })
})
