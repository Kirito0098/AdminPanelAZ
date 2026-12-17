// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RemoteHostsCard from '@/components/proxy/RemoteHostsCard'
import type { Node, NodeHaContext, NodeSyncGroup } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  allowFirstRemoteHost: vi.fn(),
  getNodeRemoteHosts: vi.fn(async () => ({
    hosts: ['203.0.113.10'],
    apply_to_wireguard: false,
  })),
  putNodeRemoteHosts: vi.fn(),
  getProxyNodeStatus: vi.fn(),
  putProxyDestination: vi.fn(),
  putProxyNodeStatus: vi.fn(),
  updateNode: vi.fn(),
}))

const nodeCtx = vi.hoisted(() => ({
  syncGroups: [] as NodeSyncGroup[],
  activeNode: null as Node | null,
  activeNodeHa: null as NodeHaContext | null,
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))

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

beforeEach(() => {
  api.getNodeRemoteHosts.mockClear()
  nodeCtx.syncGroups = [group]
  nodeCtx.activeNode = null
  nodeCtx.activeNodeHa = null
})

afterEach(cleanup)

async function renderCard(nodeId: number) {
  render(<RemoteHostsCard nodeId={nodeId} />)
  return (await screen.findByLabelText('Первый адрес — слот входа / прокси')) as HTMLInputElement
}

describe('RemoteHostsCard: read-only по выбранному узлу', () => {
  it('блокирует адреса выбранной HA-реплики', async () => {
    const input = await renderCard(11)
    expect(input.disabled).toBe(true)
  })

  it('разрешает адреса standalone-узла при активной реплике', async () => {
    nodeCtx.activeNodeHa = {
      sync_group_id: 1,
      shared_domain: 'ovpn.example.com',
      group_name: 'EU-HA',
      role: 'replica',
      primary_node_id: 10,
      sync_mode: 'manual_full',
      sync_status: 'synced',
    }
    const input = await renderCard(13)
    expect(input.disabled).toBe(false)
  })
})

describe('RemoteHostsCard: загрузка списка адресов', () => {
  it('не даёт добавить или сохранить адреса до ответа GET', async () => {
    let resolveHosts!: (value: { hosts: string[]; apply_to_wireguard: boolean }) => void
    const pending = new Promise<{ hosts: string[]; apply_to_wireguard: boolean }>((resolve) => {
      resolveHosts = resolve
    })
    api.getNodeRemoteHosts.mockImplementationOnce(() => pending)

    render(<RemoteHostsCard nodeId={10} />)

    const add = screen.getByRole('button', { name: /Добавить адрес/ }) as HTMLButtonElement
    const save = screen.getByRole('button', { name: /Сохранить адреса/ }) as HTMLButtonElement
    expect(screen.getByText(/Загрузка адресов/)).toBeTruthy()
    expect(add.disabled).toBe(true)
    expect(save.disabled).toBe(true)
    fireEvent.click(add)
    fireEvent.click(save)
    expect(api.putNodeRemoteHosts).not.toHaveBeenCalled()

    resolveHosts({ hosts: ['203.0.113.10'], apply_to_wireguard: false })
    const input = (await screen.findByLabelText('Первый адрес — слот входа / прокси')) as HTMLInputElement
    expect(input.value).toBe('203.0.113.10')
    expect(input.disabled).toBe(false)
  })
})
