// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodesPage from '@/pages/NodesPage'
import { RouteCheck, type RouteReport } from '@/components/nodes/Fleet'
import { loadReports, saveReport } from '@/components/nodes/routeReports'
import { routeTarget } from '@/components/nodes/infrastructure'
import type { BackgroundTask, Node, NodeSyncGroup, User } from '@/types'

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
  defaultNodeId: null as number | null,
  nodes: [] as Node[],
  syncGroups: [] as unknown[],
  syncGroupsLoaded: true,
  syncGroupsError: null as string | null,
  refresh: vi.fn(),
  refreshNodes: vi.fn(),
  refreshSyncGroups: vi.fn(),
  applySyncGroups: vi.fn(),
  activate: vi.fn(),
  makeDefault: vi.fn(),
  deleteNode: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const poll = vi.hoisted(() => ({ startPoll: vi.fn() }))
const feats = vi.hoisted(() => ({ provisioning: false, nodes: true, proxy: false }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'admin' } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    features: { proxy_nodes: feats.proxy },
    isEnabled: (key: string) => (key === 'nodes' && feats.nodes) || (key === 'user_provisioning' && feats.provisioning),
  }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/hooks/useBackgroundTaskPoll', () => ({
  useBackgroundTaskPoll: () => ({ task: null, polling: false, startPoll: poll.startPoll }),
}))
vi.mock('@/components/proxy/ProxyHubView', () => ({ default: () => <div data-testid="proxy-hub" /> }))
vi.mock('@/components/nodes/NodeSyncGroupSection', () => ({ default: () => null }))
vi.mock('@/components/nodes/NodeOfflineNotifyCard', () => ({ default: () => null }))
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
    <MemoryRouter initialEntries={['/nodes?tab=nodes']}>
      <NodesPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  feats.nodes = true
  feats.proxy = false
  feats.provisioning = false
  nodeCtx.loading = false
  nodeCtx.activeNode = null
  nodeCtx.defaultNodeId = null
  nodeCtx.nodes = []
  nodeCtx.syncGroups = []
  nodeCtx.syncGroupsLoaded = true
  nodeCtx.syncGroupsError = null
  nodeCtx.refresh.mockReset().mockResolvedValue(undefined)
  nodeCtx.refreshNodes.mockReset().mockResolvedValue(undefined)
  nodeCtx.refreshSyncGroups.mockReset().mockResolvedValue(undefined)
  nodeCtx.applySyncGroups.mockReset()
  nodeCtx.activate.mockReset().mockResolvedValue(undefined)
  nodeCtx.makeDefault.mockReset().mockResolvedValue(undefined)
  nodeCtx.deleteNode.mockReset()
  api.checkNodeHealth.mockReset().mockResolvedValue({ node_id: 1, status: 'online', health: {} })
  api.createNode.mockReset()
  api.discoverSshHostKey.mockReset()
  api.listNodeTransports.mockReset().mockResolvedValue({ items: [] })
  api.patchNodeTransport.mockReset().mockResolvedValue({})
  api.preflightNodeTransport.mockReset().mockResolvedValue({ ok: true })
  api.getNodeMtlsStatus.mockReset().mockResolvedValue({ ready: true, writable: true })
  api.rollingNodeUpdate.mockReset()
  api.rotateNodeApiKey.mockReset()
  api.restartNodeAgent.mockReset()
  api.updateNode.mockReset()
  api.getNodes.mockReset()
  api.getNodeSyncGroups.mockReset().mockResolvedValue([])
  api.getActiveNode.mockReset().mockResolvedValue({ node: null, ha: null })
  api.activateNode.mockReset()
  api.deleteNode.mockReset()
  poll.startPoll.mockReset()
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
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
    fireEvent.click(screen.getByRole('button', { name: 'Обновить агентов по очереди' }))
    expect(api.rollingNodeUpdate).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByRole('button', { name: 'Обновить' }))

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
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' }), makeNode({ id: 2, name: 'node-2' })]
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
    const messages = [...notif.error.mock.calls, ...notif.warning.mock.calls].map((call) => String(call[0])).join(' ')
    expect(messages).toContain('node-1')
    expect(messages).toContain('HTTPS не отвечает')
  })
})

describe('NodesPage: ошибка загрузки списка узлов', () => {
  it('показывает отказ HA один раз и сохраняет доступный список узлов', async () => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-alpha' })]
    nodeCtx.syncGroupsError = 'HA unavailable'
    nodeCtx.refreshSyncGroups.mockRejectedValue(new api.ApiError(nodeCtx.syncGroupsError, 503))

    renderPage()

    expect(await screen.findByText('node-alpha')).toBeTruthy()
    expect(screen.getAllByText('HA unavailable')).toHaveLength(1)
  })

  it('показывает ошибку с «Повторить», а не пустое состояние «Нет узлов»', async () => {
    nodeCtx.refreshNodes.mockRejectedValue(new api.ApiError('Список узлов недоступен', 502))

    renderPage()

    expect(await screen.findByText('Список узлов недоступен')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет узлов')).toBeNull()
  })

  it('ошибка необязательного статуса mTLS не прячет список узлов', async () => {
    api.getNodeMtlsStatus.mockRejectedValue(new api.ApiError('mTLS недоступен', 500))
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-alpha' }), makeNode({ id: 2, name: 'node-beta' })]

    renderPage()

    expect(await screen.findByText('node-alpha')).toBeTruthy()
    expect(screen.getByText('node-beta')).toBeTruthy()
    expect(screen.queryByText('Нет узлов')).toBeNull()
  })
})

describe('NodesPage обновление списка', () => {
  beforeEach(() => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' })]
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

  it('«Здоровье» обновляет только узлы и группы, без полного спиннера и без лишних запросов', async () => {
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()

    const nodesBefore = api.getNodes.mock.calls.length
    const groupsBefore = api.getNodeSyncGroups.mock.calls.length
    const activeBefore = api.getActiveNode.mock.calls.length

    fireEvent.click(screen.getByTitle('Здоровье'))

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

    fireEvent.click(screen.getAllByRole('button', { name: 'Обновить' })[0])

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
    nodeCtx.refresh.mockImplementation(async () => {
      await api.getActiveNode()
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
  it('на десктопе действие «Выдать этот сервер пользователям» доступно только при включённом модуле', async () => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' })]
    const disabledView = renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()
    expect(screen.queryByTitle('Выдать этот сервер пользователям')).toBeNull()
    disabledView.unmount()

    feats.provisioning = true
    renderPage()
    expect(await screen.findByText('node-1')).toBeTruthy()
    expect(screen.getByTitle('Выдать этот сервер пользователям')).toBeTruthy()
  })
})

describe('NodesPage: удаление узла с клиентами', () => {
  it('показывает число клиентов и не удаляет без имени узла', async () => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1', client_count: 12 })]
    renderPage()
    fireEvent.click(await screen.findByLabelText('Выбрать node-1'))
    fireEvent.click(screen.getByRole('button', { name: /Удалить \(1\)/ }))

    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('node-1')
    expect(dialog.textContent).toContain('12')
    const confirm = screen.getByRole('button', { name: 'Удалить выбранные' }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
  })
})

it.each([true, false])('без модуля узлов доступность прокси задаётся отдельно (%s)', (proxy) => {
  feats.nodes = false
  feats.proxy = proxy
  renderPage()
  expect(Boolean(screen.queryByTestId('proxy-hub'))).toBe(proxy)
  expect(nodeCtx.refreshSyncGroups).not.toHaveBeenCalled()
  expect(api.getNodeMtlsStatus).not.toHaveBeenCalled()
})

describe('NodesPage: открытый и основной узел', () => {
  beforeEach(() => {
    nodeCtx.nodes = [makeNode({ id: 1, name: 'node-1' }), makeNode({ id: 2, name: 'node-2' })]
    nodeCtx.activeNode = nodeCtx.nodes[0]
    nodeCtx.defaultNodeId = 1
  })

  it('«Открыть» не меняет узел пользователей', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Открыть' }))

    await waitFor(() => expect(nodeCtx.activate).toHaveBeenCalledWith(2))
    expect(nodeCtx.makeDefault).not.toHaveBeenCalled()
  })

  it('основной узел меняется только после подтверждения', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Сделать основным для пользователей' }))
    const dialog = await screen.findByRole('dialog')
    expect(nodeCtx.makeDefault).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Сделать основным для пользователей' }))

    await waitFor(() => expect(nodeCtx.makeDefault).toHaveBeenCalledWith(2))
    expect(nodeCtx.activate).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

it('records a failed HA replica separately from primary health and the last successful sync', async () => {
  const primary = makeNode({ id: 1, name: 'primary' })
  const replica = makeNode({ id: 2, name: 'secondary' })
  const group = {
    primary_node_id: 1,
    replica_node_ids: [2],
    sync_status: 'synced',
    ready: true,
    name: 'pair',
  } as NodeSyncGroup
  api.checkNodeHealth
    .mockResolvedValueOnce({ status: 'online', health: {} })
    .mockResolvedValueOnce({ status: 'offline', health: { last_error: 'qa-failure' } })
  const report = vi.fn<(report: RouteReport) => void>()
  render(
    <RouteCheck
      groupsKnown
      nodes={[primary, replica]}
      groups={[group]}
      active={primary}
      close={vi.fn()}
      refresh={vi.fn()}
      onReport={report}
    />,
  )
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Проверить/ }))
  await waitFor(() => expect(report).toHaveBeenCalledOnce())
  const { checks } = report.mock.calls[0][0]
  expect(checks.map((item) => item.result)).toEqual(['ok', 'error', 'ok'])
  expect(checks[1].detail).toContain('qa-failure')
})

it('retains the original failure after recovery, scoped to the administrator and entry node', async () => {
  const admin = { id: 10, username: 'operator' } as User
  const primary = makeNode({ created_at: '2026-10-10', name: 'vpn' })
  const replica = makeNode({ id: 2, name: 'secondary' })
  const group = {
    name: 'pair', primary_node_id: 1, replica_node_ids: [2], sync_status: 'failed',
    ready: false, last_sync_error: 'secret-ha',
  } as NodeSyncGroup
  api.checkNodeHealth.mockResolvedValueOnce({ status: 'online', health: {} })
    .mockResolvedValueOnce({ status: 'offline', health: { error_code: 'node_timeout', last_error: 'secret-key' } })
  const check = () => (
    <RouteCheck groupsKnown nodes={[primary, replica]} groups={[group]} active={primary}
      close={vi.fn()} refresh={vi.fn()} onReport={(report) => saveReport(admin, report)} />
  )
  const view = render(check())
  const start = () => fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Проверить/ }))
  start()
  await waitFor(() => expect(loadReports(admin, primary)).toHaveLength(1))
  const first = loadReports(admin, primary)[0]
  expect(first.checks.map((c) => c.result)).toEqual(['ok', 'error', 'error'])
  expect(JSON.stringify(first)).not.toContain('secret-')
  group.sync_status = 'synced'
  group.ready = true
  view.rerender(check())
  start()
  await waitFor(() => expect(loadReports(admin, primary)).toHaveLength(2))
  view.unmount()
  const stored = loadReports(admin, primary)
  expect(stored[1]).toEqual(first)
  expect(stored[0].checks.map((c) => c.result)).toEqual(['ok', 'ok', 'ok'])
  expect(loadReports({ ...admin, id: 11 }, primary)).toEqual([])
  expect(loadReports(admin, { ...primary, id: 3 })).toEqual([])
  expect(loadReports(admin, { ...primary, created_at: '2026-11-11' })).toEqual([])
})

it('does not infer traffic from a monitoring link, DNS or an ambiguous IP', () => {
  const proxy = makeNode({ id: 3, node_kind: 'proxy', destination_ip: '192.0.2.2', linked_vpn_node_id: 1 })
  const observed = makeNode({ id: 1, host: 'vpn.example.org' })
  const target = makeNode({ id: 2, metadata: { server_ip: '192.0.2.2' } })
  expect(routeTarget(proxy, [observed])).toBeNull()
  expect(routeTarget(proxy, [observed, target])).toBe(target)
  expect(routeTarget(proxy, [{ ...observed, host: '192.0.2.2' }, target])).toBeNull()
})
