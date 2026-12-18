// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodeSelector from '@/components/NodeSelector'
import type { Node, NodeHaContext, NodeSyncGroup } from '@/types'

const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as Node | null,
  activeNodeHa: null as NodeHaContext | null,
  nodes: [] as Node[],
  syncGroups: [] as NodeSyncGroup[],
  syncGroupsLoaded: true,
  syncGroupsError: null as string | null,
  activate: vi.fn(async () => undefined),
}))

vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))

// Radix Select нативно набирается в jsdom плохо: для проверки логики выбора
// примитивы заменены обычным <select>, значения пунктов (group:N/node:N) те же.
vi.mock('@/components/ui/select', () => ({
  Select: ({
    value,
    onValueChange,
    children,
  }: {
    value: string
    onValueChange: (value: string) => void
    children: React.ReactNode
  }) => (
    <select
      aria-label="Выбор узла"
      value={value}
      onChange={(event) => onValueChange(event.target.value)}
    >
      {children}
    </select>
  ),
  SelectTrigger: () => null,
  SelectValue: () => null,
  SelectContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  SelectItem: ({ value }: { value: string; children: React.ReactNode }) => (
    <option value={value}>{value}</option>
  ),
}))

function node(id: number, name: string): Node {
  return {
    id,
    name,
    host: `10.0.0.${id}`,
    status: 'online',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

const group: NodeSyncGroup = {
  id: 1,
  name: 'EU-HA',
  shared_domain: 'ovpn.example.com',
  primary_node_id: 10,
  replica_node_ids: [11],
  replica_node_names: ['replica-11'],
  sync_mode: 'manual_full',
  sync_status: 'synced',
  created_at: '2026-01-01T00:00:00',
  updated_at: '2026-01-01T00:00:00',
}

const replicaHa: NodeHaContext = {
  sync_group_id: 1,
  shared_domain: 'ovpn.example.com',
  group_name: 'EU-HA',
  role: 'replica',
  primary_node_id: 10,
  sync_mode: 'manual_full',
  sync_status: 'synced',
}

beforeEach(() => {
  nodeCtx.activate.mockClear()
  nodeCtx.loading = false
  nodeCtx.activeNode = node(11, 'replica-11')
  nodeCtx.activeNodeHa = replicaHa
  nodeCtx.nodes = [node(10, 'primary-10'), node(11, 'replica-11')]
  nodeCtx.syncGroups = [group]
  nodeCtx.syncGroupsLoaded = true
  nodeCtx.syncGroupsError = null
})

afterEach(cleanup)

function renderSelector(path = '/monitoring') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <NodeSelector />
    </MemoryRouter>,
  )
}

describe('NodeSelector: активная реплика HA-группы', () => {
  it('выбор группы активирует primary, а не оставляет реплику активной', () => {
    renderSelector()
    const select = screen.getByLabelText('Выбор узла') as HTMLSelectElement
    expect(select.value).toBe('group:1')

    fireEvent.change(select, { target: { value: 'group:1' } })

    expect(nodeCtx.activate).toHaveBeenCalledWith(10)
  })

  it('при активном primary выбор группы не дёргает активацию', () => {
    nodeCtx.activeNode = node(10, 'primary-10')
    nodeCtx.activeNodeHa = { ...replicaHa, role: 'primary' }
    renderSelector()
    const select = screen.getByLabelText('Выбор узла') as HTMLSelectElement
    expect(select.value).toBe('group:1')

    fireEvent.change(select, { target: { value: 'group:1' } })

    expect(nodeCtx.activate).not.toHaveBeenCalled()
  })
})

describe('NodeSelector: ошибка загрузки HA-групп', () => {
  it('не включает HA-селектор до успешной загрузки групп', () => {
    nodeCtx.syncGroupsLoaded = false
    renderSelector('/monitoring')

    const select = screen.getByLabelText('Выбор узла') as HTMLSelectElement
    const values = Array.from(select.options).map((option) => option.value)
    expect(select.value).not.toBe('group:1')
    expect(values).not.toContain('group:1')
    expect(values).not.toContain('11')
  })
})

describe('NodeSelector: вне HA-страниц', () => {
  it('не предлагает для активации HA-реплику', () => {
    nodeCtx.activeNode = node(10, 'primary-10')
    nodeCtx.activeNodeHa = null
    nodeCtx.nodes = [node(10, 'primary-10'), node(11, 'replica-11'), node(13, 'standalone-13')]
    renderSelector('/nodes')
    const select = screen.getByLabelText('Выбор узла') as HTMLSelectElement
    const values = Array.from(select.options).map((option) => option.value)

    expect(values).toContain('10')
    expect(values).toContain('13')
    expect(values).not.toContain('11')
  })
})
