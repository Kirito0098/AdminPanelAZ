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
  it('не предлагает «Приостановить» для администратора', () => {
    render(<UsersTable {...props} users={[user('admin')]} />)
    expect(screen.queryByText('Приостановить')).toBeNull()
    expect(screen.queryByText('Возобновить')).toBeNull()
  })

  it('предлагает «Приостановить» обычному абоненту', () => {
    render(<UsersTable {...props} users={[user('user')]} />)
    expect(screen.getByText('Приостановить')).toBeTruthy()
  })

  it('администратору с приостановкой оставляет «Возобновить»', () => {
    const admin = { ...user('admin'), suspended_at: '2026-01-02T00:00:00' }
    render(<UsersTable {...props} users={[admin]} />)
    expect(screen.getByText('Возобновить')).toBeTruthy()
    expect(screen.queryByText('Приостановить')).toBeNull()
  })
})
