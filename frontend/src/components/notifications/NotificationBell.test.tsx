// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import NotificationBell from './NotificationBell'

const auth = vi.hoisted(() => ({
  user: { id: 1, role: 'admin' } as { id: number; role: string } | null,
}))

const center = vi.hoisted(() => ({
  bellItems: [],
  counts: { unread: 0, attention: 0, snoozed: 0, hidden: 0, by_category: {} },
  unreadCount: 0,
  markAllRead: vi.fn(),
  setState: vi.fn(),
  bellLoading: false,
  bellError: false,
  refetchBell: vi.fn(),
  streamError: false,
  retryStream: vi.fn(),
}))

vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }))
vi.mock('@/context/NotificationCenterContext', () => ({
  useNotificationCenter: () => center,
  BELL_PREVIEW_LIMIT: 8,
}))

beforeEach(() => {
  auth.user = { id: 1, role: 'admin' }
})

afterEach(cleanup)

describe('NotificationBell: бейдж непрочитанных', () => {
  it('стоит на углу кнопки, а не на иконке, и держит ширину для 9+', () => {
    center.unreadCount = 12
    render(
      <MemoryRouter>
        <NotificationBell />
      </MemoryRouter>,
    )

    const badges = screen.getAllByText('9+')
    expect(badges).toHaveLength(2) // desktop + mobile
    for (const badge of badges) {
      for (const cls of ['absolute', '-right-1', '-top-1', 'h-4', 'min-w-4', 'justify-center', 'tabular-nums']) {
        expect(badge.classList.contains(cls)).toBe(true)
      }
      expect(badge.classList.contains('right-0.5')).toBe(false)
      expect(badge.parentElement?.className).not.toContain('overflow-hidden')
    }
    center.unreadCount = 0
  })
})

describe('NotificationBell: роль', () => {
  it('не показывает колокол обычному пользователю', () => {
    auth.user = { id: 2, role: 'user' }
    render(
      <MemoryRouter>
        <NotificationBell />
      </MemoryRouter>,
    )

    expect(screen.queryAllByRole('button', { name: /Уведомления/ })).toHaveLength(0)
  })

  it('показывает колокол администратору', () => {
    render(
      <MemoryRouter>
        <NotificationBell />
      </MemoryRouter>,
    )

    expect(screen.getAllByRole('button', { name: /Уведомления/ }).length).toBeGreaterThan(0)
  })
})
