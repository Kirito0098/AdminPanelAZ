// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodesPage from '@/pages/NodesPage'
import type { Node } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  checkNodeHealth: vi.fn(async () => ({ node_id: 1, status: 'online', health: {} })),
  createNode: vi.fn(),
  listNodeTransports: vi.fn(async () => ({ items: [] })),
  patchNodeTransport: vi.fn(),
  preflightNodeTransport: vi.fn(async () => ({ ok: true })),
  getNodeMtlsStatus: vi.fn(async () => ({ ready: true, writable: true })),
  rollingNodeUpdate: vi.fn(),
  rotateNodeApiKey: vi.fn(),
  restartNodeAgent: vi.fn(),
  updateNode: vi.fn(),
  getNodes: vi.fn(),
  getNodeSyncGroups: vi.fn(async () => []),
  getActiveNode: vi.fn(async () => ({ node: null, ha: null })),
  activateNode: vi.fn(),
  deleteNode: vi.fn(),
}))

const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as Node | null,
  nodes: [] as Node[],
  syncGroups: [] as unknown[],
  syncGroupsLoaded: true,
  refresh: vi.fn(),
  refreshNodes: vi.fn(),
  refreshSyncGroups: vi.fn(),
  applySyncGroups: vi.fn(),
  activate: vi.fn(),
  deleteNode: vi.fn(),
}))

const feats = vi.hoisted(() => ({ provisioning: false }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    features: {},
    isEnabled: (key: string) => (key === 'user_provisioning' ? feats.provisioning : false),
  }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => nodeCtx,
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }),
}))
vi.mock('@/hooks/useBackgroundTaskPoll', () => ({
  useBackgroundTaskPoll: () => ({ task: null, polling: false, startPoll: vi.fn() }),
}))
vi.mock('@/components/nodes/NodeSyncGroupSection', () => ({ default: () => null }))
vi.mock('@/components/nodes/NodeOfflineNotifyCard', () => ({ default: () => null }))
vi.mock('@/components/nodes/ProxyNodePanel', () => ({
  default: () => null,
  AZ_PROXY_SH_DOCS_URL: 'https://example.com/proxy.sh',
}))
vi.mock('@/components/NodeUpdateDialog', () => ({ default: () => null }))

function makeNode(patch: Partial<Node>): Node {
  return {
    id: 1,
    name: 'node-1',
    host: 'vpn.example.com',
    port: 9100,
    is_local: false,
    status: 'online',
    transport: 'http',
    mtls_enabled: false,
    node_kind: 'vpn',
    ssh_host: null,
    ssh_port: null,
    ssh_username: null,
    ssh_key_configured: false,
    linked_vpn_node_id: null,
    portal_label: null,
    last_seen_at: '2026-12-12T00:00:00',
    metadata: {},
    ...patch,
  } as Node
}

function renderPage() {
  return render(
    <MemoryRouter>
      <NodesPage />
    </MemoryRouter>,
  )
}

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: query.includes('1280px'),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

beforeEach(() => {
  vi.clearAllMocks()
  feats.provisioning = false
  nodeCtx.activeNode = null
  nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' })]
  nodeCtx.syncGroups = []
  nodeCtx.syncGroupsLoaded = true
  nodeCtx.refreshNodes.mockImplementation(async () => {
    await api.getNodes()
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' })]
  })
  nodeCtx.refreshSyncGroups.mockImplementation(async () => {
    await api.getNodeSyncGroups()
  })
  nodeCtx.refresh.mockImplementation(async () => {
    await api.getActiveNode()
  })
})

afterEach(cleanup)

describe('NodesPage обновление списка', () => {
  it('«Здоровье» обновляет только узлы и группы, без полного спиннера и без лишних запросов', async () => {
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    const nodesBefore = api.getNodes.mock.calls.length
    const groupsBefore = api.getNodeSyncGroups.mock.calls.length
    const activeBefore = api.getActiveNode.mock.calls.length

    fireEvent.click(screen.getByTitle('Проверить связь'))

    await act(async () => {
      await Promise.resolve()
    })

    expect(api.checkNodeHealth).toHaveBeenCalledTimes(1)
    expect(api.getNodes.mock.calls.length).toBe(nodesBefore + 1)
    expect(api.getNodeSyncGroups.mock.calls.length).toBe(groupsBefore + 1)
    expect(api.getActiveNode.mock.calls.length).toBe(activeBefore)
    expect(screen.queryByText('Загрузка узлов...')).toBeNull()
  })

  it('«Обновить» перечитывает все четыре источника', async () => {
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    const mtlsBefore = api.getNodeMtlsStatus.mock.calls.length
    const nodesBefore = api.getNodes.mock.calls.length
    const groupsBefore = api.getNodeSyncGroups.mock.calls.length
    const activeBefore = api.getActiveNode.mock.calls.length

    fireEvent.click(screen.getByRole('button', { name: /Обновить/ }))

    await act(async () => {
      await Promise.resolve()
    })

    expect(api.getNodeMtlsStatus.mock.calls.length).toBe(mtlsBefore + 1)
    expect(api.getNodes.mock.calls.length).toBe(nodesBefore + 1)
    expect(api.getNodeSyncGroups.mock.calls.length).toBe(groupsBefore + 1)
    expect(api.getActiveNode.mock.calls.length).toBe(activeBefore + 1)
  })
})

describe('NodesPage правило mTLS', () => {
  beforeEach(() => {
    nodeCtx.nodes = [
      makeNode({ id: 1, name: 'http-node', transport: 'http' }),
      makeNode({ id: 2, name: 'ssh-node', transport: 'ssh' }),
    ]
    nodeCtx.refreshNodes.mockImplementation(async () => {
      await api.getNodes()
      nodeCtx.nodes = [
        makeNode({ id: 1, name: 'http-node', transport: 'http' }),
        makeNode({ id: 2, name: 'ssh-node', transport: 'ssh' }),
      ]
    })
    nodeCtx.refreshSyncGroups.mockImplementation(async () => {
      await api.getNodeSyncGroups()
    })
  })

  it('кандидаты — только удалённые VPN на HTTP: SSH-узел не считается', async () => {
    renderPage()
    expect(await screen.findByText('http-node')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Выбрать http-node'))
    fireEvent.click(screen.getByLabelText('Выбрать ssh-node'))

    const bar = screen.getByText('Выбрать все').closest('div')
    expect(bar ? bar.textContent : '').toContain('Включить mTLS (1)')

    fireEvent.click(screen.getByRole('button', { name: /Включить mTLS/ }))

    expect(await screen.findByText('Включить mTLS на 1 узл(ах)?')).toBeTruthy()
  })

  it('только SSH-узлы — кнопка mTLS недоступна', async () => {
    renderPage()
    expect(await screen.findByText('ssh-node')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Выбрать ssh-node'))

    expect(screen.getByRole('button', { name: /Включить mTLS/ }).getAttribute('disabled')).not.toBeNull()
  })
})

describe('NodesPage выдать пользователям', () => {
  it('на десктопе есть действие «Выдать этот сервер пользователям»', async () => {
    feats.provisioning = true
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    const button = screen.getByTitle('Выдать этот сервер пользователям')
    expect(button).toBeTruthy()
  })
})
