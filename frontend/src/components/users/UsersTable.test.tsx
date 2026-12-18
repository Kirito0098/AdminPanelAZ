// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UsersTable from './UsersTable'
import type { User } from '@/types'

vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))

vi.mock('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuSeparator: () => null,
}))

function user(role: User['role']): User {
  return {
    id: 7,
    username: 'someone',
    role,
    is_active: true,
    suspended_at: null,
    provision_state: 'active',
    plan_node_ids: [],
    config_count: 1,
    config_quota: null,
    traffic_limit_bytes: null,
    access_until: null,
    last_seen_at: null,
    created_at: '2026-01-01T00:00:00',
    telegram_id: null,
    client_base_name: 'someone',
  } as unknown as User
}

const props = {
  selectedIds: [],
  onSelectChange: vi.fn(),
  onOpen: vi.fn(),
  onExtend: vi.fn(),
  onResetTraffic: vi.fn(),
  onSuspend: vi.fn(),
  onResume: vi.fn(),
  onDelete: vi.fn(),
  onRetryDelete: vi.fn(),
  sortKey: 'username' as const,
  sortDir: 'asc' as const,
  onSortChange: vi.fn(),
  actionBusyId: null,
}

afterEach(cleanup)

describe('UsersTable: приостановка администратора', () => {
  const cases: Array<{
    name: string
    role: User['role']
    suspendedAt: string | null
    suspend: boolean
    resume: boolean
  }> = [
    { name: 'администратору', role: 'admin', suspendedAt: null, suspend: false, resume: false },
    { name: 'обычному абоненту', role: 'user', suspendedAt: null, suspend: true, resume: false },
    {
      name: 'приостановленному администратору',
      role: 'admin',
      suspendedAt: '2026-01-02T00:00:00',
      suspend: false,
      resume: true,
    },
  ]

  it.each(cases)('меню действий для $name', ({ role, suspendedAt, suspend, resume }) => {
    const item = { ...user(role), suspended_at: suspendedAt }
    render(<UsersTable {...props} users={[item]} />)
    expect(screen.queryByText('Приостановить') !== null).toBe(suspend)
    expect(screen.queryByText('Возобновить') !== null).toBe(resume)
  })
})
