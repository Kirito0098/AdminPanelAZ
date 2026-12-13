// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UserStatsSection from './UserStatsSection'

const api = vi.hoisted(() => ({
  getUserStats: vi.fn(async () => ({
    rows: [
      {
        node_id: 3,
        vpn_type: 'openvpn',
        period_bytes: 1024,
        total_bytes: 2048,
        total_sessions: 2,
        last_seen_at: '2026-12-12T10:00:00',
        daily: [{ date: '2026-12-12', bytes: 1024 }],
      },
    ],
    totals: { received: 512, sent: 512, bytes: 1024, sessions: 2 },
  })),
}))

vi.mock('@/api/users', () => api)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ error: vi.fn() }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    nodes: [
      { id: 3, name: 'fi-1', portal_label: null },
      { id: 4, name: 'de-2', portal_label: 'Berlin' },
    ],
  }),
}))

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('UserStatsSection: имена узлов', () => {
  it('в колонке «Узел» показывает имя узла, а не его номер', async () => {
    render(<UserStatsSection userId={7} />)

    expect(await screen.findByText('fi-1')).toBeTruthy()
    expect(screen.queryByText('3')).toBeNull()
  })
})
