// @vitest-environment jsdom
import { useEffect } from 'react'
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { NodeProvider, useNode } from './NodeContext'
import { applyExpectedNodeHeader } from '@/lib/expectedNode'
import type { Node, NodeSyncGroup } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    payload?: unknown
    constructor(message: string, status = 500, payload?: unknown) {
      super(message)
      this.name = 'ApiError'
      this.status = status
      this.payload = payload
    }
  },
  getActiveNode: vi.fn(),
  getNodes: vi.fn(),
  getNodeSyncGroups: vi.fn(),
  activateNode: vi.fn(),
  deleteNode: vi.fn(),
}))

const authState = vi.hoisted(() => ({
  user: { id: 1, username: 'admin', role: 'admin' } as { id: number; role: string } | null,
}))

const notify = vi.hoisted(() => ({ warning: vi.fn() }))

const interval = vi.hoisted(() => ({ mock: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: authState.user }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notify }))
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: interval.mock }))

function makeNode(id: number): Node {
  return {
    id,
    name: `node-${id}`,
    host: `10.0.0.${id}`,
    status: 'online',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

function makeGroup(id: number): NodeSyncGroup {
  return {
    id,
    name: `group-${id}`,
    shared_domain: 'ovpn.example.com',
    primary_node_id: 10,
    replica_node_ids: [11],
    replica_node_names: ['node-11'],
    sync_mode: 'manual_full',
    sync_status: 'synced',
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
  }
}

let ctx: ReturnType<typeof useNode>

function Consumer() {
  ctx = useNode()
  return <div data-testid="nodes">{ctx.nodes.map((node) => node.id).join(',')}</div>
}

async function renderReady() {
  render(
    <NodeProvider>
      <Consumer />
    </NodeProvider>,
  )
  await waitFor(() => {
    expect(ctx.loading).toBe(false)
    expect(ctx.nodesLoading).toBe(false)
    expect(ctx.syncGroupsLoaded).toBe(true)
  })
}

beforeEach(() => {
  authState.user = { id: 1, role: 'admin' }
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  interval.mock.mockClear()
  api.getActiveNode.mockResolvedValue({ node: null, ha: null })
  api.getNodes.mockResolvedValue([])
  api.getNodeSyncGroups.mockResolvedValue([])
})

afterEach(cleanup)

describe('NodeContext: ошибка загрузки HA-групп', () => {
  it('сохраняет последние успешные группы, выставляет ошибку и сбрасывает loaded до повтора', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    expect(ctx.syncGroups).toHaveLength(1)
    expect(ctx.syncGroupsError).toBeNull()

    api.getNodeSyncGroups.mockRejectedValue(new api.ApiError('Сервис недоступен', 503))
    await act(async () => {
      await expect(ctx.refreshSyncGroups()).rejects.toThrow('Сервис недоступен')
    })

    await waitFor(() => expect(ctx.syncGroupsError).toBe('Сервис недоступен'))
    expect(ctx.syncGroups).toHaveLength(1)
    expect(ctx.syncGroupsLoaded).toBe(false)

    api.getNodeSyncGroups.mockResolvedValue([makeGroup(2)])
    await act(async () => {
      await ctx.refreshSyncGroups()
    })

    await waitFor(() => expect(ctx.syncGroupsError).toBeNull())
    expect(ctx.syncGroupsLoaded).toBe(true)
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])
  })

  it('при первой ошибке не сообщает, что список групп успешно загружен', async () => {
    api.getNodeSyncGroups.mockRejectedValue(new api.ApiError('Группы недоступны', 500))
    render(
      <NodeProvider>
        <Consumer />
      </NodeProvider>,
    )

    await waitFor(() => expect(ctx.syncGroupsError).toBe('Группы недоступны'))
    expect(ctx.syncGroupsLoaded).toBe(false)
    expect(ctx.syncGroups).toEqual([])
  })
})

describe('NodeContext: устаревшие ответы', () => {
  it('не применяет поздний ответ refreshNodes', async () => {
    await renderReady()
    let resolveFirst!: (value: Node[]) => void
    let resolveSecond!: (value: Node[]) => void
    api.getNodes
      .mockImplementationOnce(
        () =>
          new Promise<Node[]>((resolve) => {
            resolveFirst = resolve
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Node[]>((resolve) => {
            resolveSecond = resolve
          }),
      )

    let first!: Promise<void>
    let second!: Promise<void>
    await act(async () => {
      first = ctx.refreshNodes()
      second = ctx.refreshNodes()
    })
    await act(async () => {
      resolveSecond([makeNode(2)])
      await second
    })
    expect(ctx.nodes.map((node) => node.id)).toEqual([2])

    await act(async () => {
      resolveFirst([makeNode(1)])
      await first
    })
    expect(ctx.nodes.map((node) => node.id)).toEqual([2])
  })

  it('не применяет поздний ответ refreshSyncGroups', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    let resolveFirst!: (value: NodeSyncGroup[]) => void
    let resolveSecond!: (value: NodeSyncGroup[]) => void
    api.getNodeSyncGroups
      .mockImplementationOnce(
        () =>
          new Promise<NodeSyncGroup[]>((resolve) => {
            resolveFirst = resolve
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<NodeSyncGroup[]>((resolve) => {
            resolveSecond = resolve
          }),
      )

    let first!: Promise<void>
    let second!: Promise<void>
    await act(async () => {
      first = ctx.refreshSyncGroups()
      second = ctx.refreshSyncGroups()
    })
    await act(async () => {
      resolveSecond([makeGroup(2)])
      await second
    })
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])

    await act(async () => {
      resolveFirst([makeGroup(1)])
      await first
    })
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])
  })
})

describe('NodeContext: опрос и применение HA-групп', () => {
  it('applySyncGroups не перезапрашивает активный узел, когда группы не изменились', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    api.getActiveNode.mockClear()

    await act(async () => {
      ctx.applySyncGroups([makeGroup(1)])
      await Promise.resolve()
    })
    expect(api.getActiveNode).not.toHaveBeenCalled()

    await act(async () => {
      ctx.applySyncGroups([{ ...makeGroup(1), sync_status: 'pending' }])
    })
    await waitFor(() => expect(api.getActiveNode).toHaveBeenCalledTimes(1))
  })

  it('45-секундный опрос не дозапрашивает группы при успешно загруженном списке', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    const calls = interval.mock.mock.calls
    expect(calls.length).toBeGreaterThan(0)
    const tick = calls[calls.length - 1][0] as () => void
    api.getNodeSyncGroups.mockClear()

    await act(async () => {
      tick()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(api.getNodeSyncGroups).not.toHaveBeenCalled()
  })
})

describe('NodeContext: узел своей вкладки', () => {
  const MAIN = 1
  let unavailable: Set<number>
  let mainId: number

  /** Как сервер: без аргумента узел берётся из заголовка вкладки, null просит основной. */
  function serveNodes() {
    unavailable = new Set()
    mainId = MAIN
    api.getActiveNode.mockImplementation(async (asked?: number | null) => {
      const named = asked === undefined ? Number(sentHeaders().work) || mainId : (asked ?? mainId)
      if (unavailable.has(named)) {
        throw new api.ApiError('недоступен', 409, { code: 'work_node_unavailable' })
      }
      return { node: makeNode(named), ha: null, default_node_id: mainId }
    })
  }

  function sentHeaders() {
    const headers = new Headers()
    applyExpectedNodeHeader(headers)
    return { work: headers.get('X-Work-Node-Id'), expected: headers.get('X-Expected-Node-Id') }
  }

  /** Новая вкладка: общий localStorage, пустой sessionStorage. */
  async function openNewTab() {
    cleanup()
    sessionStorage.clear()
    await renderReady()
  }

  async function reloadTab() {
    cleanup()
    await renderReady()
  }

  beforeEach(serveNodes)

  it('выбор администратора не трогает основной узел и уходит в запросы вкладки', async () => {
    await renderReady()
    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(sentHeaders()).toEqual({ work: '1', expected: null })

    await act(() => ctx.activate(2))

    expect(api.activateNode).not.toHaveBeenCalled()
    expect(ctx.activeNode?.id).toBe(2)
    expect(ctx.defaultNodeId).toBe(MAIN)
    expect(sentHeaders()).toEqual({ work: '2', expected: null })
  })

  it('обычный пользователь по-прежнему называет только ожидаемый узел', async () => {
    localStorage.setItem('az-node:1', '2')
    authState.user = { id: 1, role: 'user' }
    render(
      <NodeProvider>
        <Consumer />
      </NodeProvider>,
    )
    await waitFor(() => expect(ctx.activeNode?.id).toBe(MAIN))
    expect(sentHeaders()).toEqual({ work: null, expected: '1' })
  })

  it('перезагрузка оставляет узел вкладки, новая вкладка берёт последний выбор', async () => {
    await renderReady()
    await act(() => ctx.activate(2))
    localStorage.setItem('az-node:1', '3') // выбрали в соседней вкладке

    await reloadTab()
    expect(ctx.activeNode?.id).toBe(2)

    await openNewTab()
    expect(ctx.activeNode?.id).toBe(3)
  })

  it('первые запросы страниц уже идут на сохранённый узел', async () => {
    localStorage.setItem('az-node:1', '2')
    const first: (string | null)[] = []
    function Page() {
      useEffect(() => {
        first.push(sentHeaders().work)
      }, [])
      return null
    }
    render(
      <NodeProvider>
        <Page />
        <Consumer />
      </NodeProvider>,
    )
    await waitFor(() => expect(ctx.loading).toBe(false))
    expect(first).toEqual(['2'])
  })

  it('пропавший узел: вкладка переходит на основной и предупреждает один раз', async () => {
    await renderReady()
    await act(() => ctx.activate(2))
    unavailable.add(2)

    await act(async () => {
      await Promise.all([ctx.refresh(), ctx.refresh()])
    })

    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(sentHeaders().work).toBe('1')
    expect(notify.warning).toHaveBeenCalledTimes(1)

    await openNewTab()
    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(notify.warning).toHaveBeenCalledTimes(1)
  })

  it('пока основной узел не ответил, запросы не уходят на него молча', async () => {
    await renderReady()
    await act(() => ctx.activate(2))
    unavailable.add(2).add(MAIN)

    await act(() => ctx.refresh())

    expect(ctx.activeNode?.id).toBe(2)
    expect(sentHeaders().work).toBe('2')
  })

  it('неудачный выбор оставляет прежний узел', async () => {
    await renderReady()
    unavailable.add(2)

    await act(async () => {
      await expect(ctx.activate(2)).rejects.toThrow('недоступен')
    })

    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(sentHeaders().work).toBe('1')
    await openNewTab()
    expect(ctx.activeNode?.id).toBe(MAIN)
  })

  it('из двух быстрых выборов остаётся последний', async () => {
    await renderReady()
    let answerSlow!: () => void
    api.getActiveNode.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answerSlow = () => resolve({ node: makeNode(2), ha: null, default_node_id: MAIN })
        }),
    )

    await act(async () => {
      const slow = ctx.activate(2)
      await ctx.activate(3)
      answerSlow()
      await slow
    })

    expect(ctx.activeNode?.id).toBe(3)
    expect(sentHeaders().work).toBe('3')
  })

  it('makeDefault меняет основной узел и оставляет вкладку на своём', async () => {
    api.activateNode.mockImplementation(async (id: number) => {
      mainId = id
      return { node: makeNode(id), ha: null, default_node_id: id }
    })
    await renderReady()

    await act(() => ctx.makeDefault(2))

    expect(ctx.defaultNodeId).toBe(2)
    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(sentHeaders().work).toBe('1')
  })

  it('удаление своего узла переводит вкладку на основной без предупреждения', async () => {
    await renderReady()
    await act(() => ctx.activate(2))
    api.deleteNode.mockImplementation(async (id: number) => {
      unavailable.add(id)
      return { message: 'ok' }
    })

    await act(async () => {
      await ctx.deleteNode(2)
    })

    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(notify.warning).not.toHaveBeenCalled()
    await openNewTab()
    expect(ctx.activeNode?.id).toBe(MAIN)
    expect(notify.warning).not.toHaveBeenCalled()
  })
})
