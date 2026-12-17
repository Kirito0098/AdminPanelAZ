// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodesPage from '@/pages/NodesPage'
import type { BackgroundTask, Node } from '@/types'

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
  discoverSshHostKey: vi.fn(),
  listNodeTransports: vi.fn(async () => ({ items: [] })),
  patchNodeTransport: vi.fn(),
  preflightNodeTransport: vi.fn(),
  getNodeMtlsStatus: vi.fn(),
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
  syncGroupsError: null as string | null,
  refresh: vi.fn(),
  refreshNodes: vi.fn(),
  refreshSyncGroups: vi.fn(),
  applySyncGroups: vi.fn(),
  activate: vi.fn(),
  deleteNode: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const poll = vi.hoisted(() => ({ startPoll: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'admin' } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ features: {}, isEnabled: () => false }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/hooks/useBackgroundTaskPoll', () => ({
  useBackgroundTaskPoll: () => ({ task: null, polling: false, startPoll: poll.startPoll }),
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

function renderPage() {
  return render(
    <MemoryRouter>
      <NodesPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  nodeCtx.activeNode = null
  nodeCtx.nodes = []
  nodeCtx.syncGroups = []
  nodeCtx.syncGroupsLoaded = true
  nodeCtx.syncGroupsError = null
  nodeCtx.refresh.mockResolvedValue(undefined)
  nodeCtx.refreshNodes.mockResolvedValue(undefined)
  nodeCtx.refreshSyncGroups.mockResolvedValue(undefined)
  api.getNodeMtlsStatus.mockResolvedValue({ ready: true, writable: true })
  api.preflightNodeTransport.mockResolvedValue({ ok: true })
  api.patchNodeTransport.mockResolvedValue({})
})

afterEach(cleanup)

describe('NodesPage: настройка SSH-узла', () => {
  it('открывает диалог SSH с заполненными полями для SSH-узла', async () => {
    nodeCtx.nodes = [
      makeNode({
        id: 2,
        name: 'ssh-node',
        transport: 'ssh',
        ssh_host: '203.0.113.10',
        ssh_port: 2222,
        ssh_username: 'root',
        ssh_key_configured: true,
      }),
    ]
    renderPage()
    expect(await screen.findByText('ssh-node')).toBeTruthy()

    fireEvent.click(screen.getByTitle('Настроить SSH'))

    const sshHost = await screen.findByLabelText('SSH-хост')
    expect((sshHost as HTMLInputElement).value).toBe('203.0.113.10')
  })
})

describe('NodesPage: rolling update разбирает результат', () => {
  it('показывает ошибку с узлом и причиной вместо зелёного успеха', async () => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' })]
    api.rollingNodeUpdate.mockResolvedValue({ task_id: 'roll-1', message: 'В очереди' })
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Выбрать node-1'))
    fireEvent.click(screen.getByRole('button', { name: 'Rolling update' }))

    await waitFor(() => expect(poll.startPoll).toHaveBeenCalled())
    const options = poll.startPoll.mock.calls[0][1] as {
      onComplete: (task: BackgroundTask) => Promise<void> | void
    }
    notif.success.mockClear()
    notif.error.mockClear()
    notif.warning.mockClear()

    const completed = {
      task_id: 'roll-1',
      task_type: 'node_update_roll',
      status: 'completed',
      message: 'Обновление узлов: 0/1, ошибок: 1',
      output: JSON.stringify({
        total: 1,
        succeeded: [],
        failed: [{ node_id: 1, node_name: 'node-1', ok: false, error: 'узел недоступен' }],
        skipped: [],
      }),
    } as BackgroundTask

    await act(async () => {
      await options.onComplete(completed)
    })

    expect(notif.success).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalledWith(expect.stringContaining('node-1'))
    expect(notif.error).toHaveBeenCalledWith(expect.stringContaining('узел недоступен'))
  })
})

describe('NodesPage: массовое включение mTLS проверяет здоровье', () => {
  it('не показывает успех, если узлы после включения offline', async () => {
    nodeCtx.nodes = [
      makeNode({ id: 1, name: 'node-1' }),
      makeNode({ id: 2, name: 'node-2' }),
    ]
    api.checkNodeHealth.mockResolvedValue({
      node_id: 1,
      status: 'offline',
      health: { error: 'HTTPS не отвечает' },
    })
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Выбрать node-1'))
    fireEvent.click(screen.getByLabelText('Выбрать node-2'))
    fireEvent.click(screen.getByRole('button', { name: /Включить mTLS \(2\)/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Включить mTLS' }))

    await waitFor(() => expect(api.patchNodeTransport).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(api.checkNodeHealth).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(notif.error.mock.calls.length + notif.warning.mock.calls.length).toBeGreaterThan(0))

    expect(notif.success).not.toHaveBeenCalled()
    const messages = [...notif.error.mock.calls, ...notif.warning.mock.calls]
      .map((call) => String(call[0]))
      .join(' ')
    expect(messages).toContain('node-1')
    expect(messages).toContain('HTTPS не отвечает')
  })
})
