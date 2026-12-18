// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react'
import { useEffect } from 'react'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const ctx = vi.hoisted(() => ({
  activate: vi.fn<(id: number) => Promise<void>>(),
  info: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  ha: {
    role: 'replica' as 'replica' | 'primary',
    primary_node_id: 1,
    primary_node_name: 'main',
    sync_group_id: 7,
    group_name: 'main',
    shared_domain: 'vpn.example.com',
    sync_mode: 'auto',
    sync_status: 'synced',
  },
}))

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNodeHa: ctx.ha,
    loading: false,
    activate: ctx.activate,
  }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ info: ctx.info, warning: ctx.warning, error: ctx.error }),
}))

import HaScopeEnforcer from '@/components/HaScopeEnforcer'

function RouteShifter({ path }: { path: string }) {
  const navigate = useNavigate()
  useEffect(() => {
    navigate(path)
  }, [path, navigate])
  return null
}

function renderAt(path: string) {
  const tree = (current: string) => (
    <MemoryRouter initialEntries={[current]}>
      <RouteShifter path={current} />
      <HaScopeEnforcer />
    </MemoryRouter>
  )
  const view = render(tree(path))
  return {
    shiftTo(next: string) {
      view.rerender(tree(next))
    },
  }
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  ctx.activate.mockReset()
  ctx.info.mockReset()
  ctx.warning.mockReset()
  ctx.error.mockReset()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('HaScopeEnforcer', () => {
  it('retries a failed switch to primary after the cooldown, not before', async () => {
    ctx.activate.mockRejectedValue(new Error('network down'))
    const { shiftTo } = renderAt('/monitoring')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(1)

    shiftTo('/traffic')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(5 * 60_000 + 1)
    shiftTo('/routing')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(2)
  })

  it('never retries a 403 for the same primary', async () => {
    const { ApiError } = await import('@/api/client')
    ctx.activate.mockRejectedValue(new ApiError('Доступ запрещён', 403))
    const { shiftTo } = renderAt('/monitoring')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(1)
    expect(ctx.warning).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(30 * 60_000)
    shiftTo('/traffic')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(1)
  })

  it('forgets the failure after a successful switch', async () => {
    ctx.activate.mockRejectedValueOnce(new Error('network down'))
    const { shiftTo } = renderAt('/monitoring')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(5 * 60_000 + 1)
    ctx.activate.mockResolvedValueOnce(undefined)
    shiftTo('/traffic')
    await flush()
    expect(ctx.activate).toHaveBeenCalledTimes(2)
    expect(ctx.info).toHaveBeenCalledTimes(1)
  })
})
