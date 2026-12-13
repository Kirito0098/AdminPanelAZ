// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodesPage from '@/pages/NodesPage'
import type { Node } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  checkNodeHealth: vi.fn(),
  createNode: vi.fn(),
  listNodeTransports: vi.fn(async () => ({ items: [] })),
  patchNodeTransport: vi.fn(),
  preflightNodeTransport: vi.fn(),
  getNodeMtlsStatus: vi.fn<() => Promise<unknown>>(),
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

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'admin' } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ features: {}, isEnabled: () => false }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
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
  nodeCtx.activeNode = null
  nodeCtx.nodes = []
  nodeCtx.syncGroups = []
  nodeCtx.syncGroupsLoaded = true
  api.getNodeMtlsStatus.mockResolvedValue({ ready: true, writable: true })
  nodeCtx.refresh.mockImplementation(async () => {
    await api.getActiveNode()
  })
  nodeCtx.refreshSyncGroups.mockImplementation(async () => {
    await api.getNodeSyncGroups()
  })
})

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter>
      <NodesPage />
    </MemoryRouter>,
  )
}

describe('NodesPage: ошибка загрузки списка узлов', () => {
  it('показывает ошибку с «Повторить», а не пустое состояние «Нет узлов»', async () => {
    nodeCtx.refreshNodes.mockRejectedValue(new api.ApiError('Список узлов недоступен', 502))

    renderPage()

    expect(await screen.findByText('Не удалось загрузить список узлов')).toBeTruthy()
    expect(screen.getByText('Список узлов недоступен')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет узлов')).toBeNull()
  })

  it('ошибка необязательного статуса mTLS не прячет список узлов', async () => {
    api.getNodeMtlsStatus.mockRejectedValue(new api.ApiError('mTLS недоступен', 500))
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-alpha' }), makeNode({ id: 2, name: 'node-beta' })]
    nodeCtx.refreshNodes.mockImplementation(async () => {
      await api.getNodes()
    })

    renderPage()

    expect(await screen.findByText('node-alpha')).toBeTruthy()
    expect(screen.getByText('node-beta')).toBeTruthy()
    expect(screen.queryByText('Нет узлов')).toBeNull()
  })
})
