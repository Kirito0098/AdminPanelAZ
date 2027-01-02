// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import RoutingOverviewTab from './RoutingOverviewTab'
import RouteDesk from './RouteDesk'
import type { RoutingWorkflowState } from './routingWorkflow'
import type { RouteBudgetInfo, RoutingOverview } from '@/types'

const api = vi.hoisted(() => ({
  getRouteBudget: vi.fn<() => Promise<unknown>>(),
  getRoutingOverview: vi.fn(),
  getRoutingResultContent: vi.fn(),
  getRoutingProviderContent: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/components/noc/MetricCard', () => ({ default: () => null }))
vi.mock('@/components/noc/StatusPanel', () => ({
  default: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
}))

function budget(used: number): RouteBudgetInfo {
  return {
    available: true,
    source: 'node',
    limit: 300,
    used,
    remaining: 300 - used,
    panel_used: used,
    finished_at: null,
    warning: null,
  }
}

const data = {
  providers: [],
  list_dir: '/var/lib/az/lists',
  config_dir: '/etc/openvpn/server/antizapret.d',
  timestamp: '2026-12-12T00:00:00',
  route_stats: {
    config_include_total: 5,
    result_route_ips_count: 100,
    result_route_ips_exists: true,
    config_include_per_file: {},
  },
} as unknown as RoutingOverview

const workflow = {
  enabledCount: 3,
  onNodeCount: 4,
  totalProviders: 6,
  steps: [],
  currentStage: null,
  nextAction: null,
  pendingCompileCount: 0,
  pendingDeployCount: 0,
  pendingCompileNames: [],
  compileRecentlyCompleted: false,
  optionalCompileRemaining: false,
  hasAlerts: false,
} as unknown as RoutingWorkflowState

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

type TabProps = Parameters<typeof RoutingOverviewTab>[0]

function renderTab(props: Partial<TabProps> = {}) {
  return render(
    <RoutingOverviewTab
      data={data}
      antifilter={null}
      workflow={workflow}
      nodeId={1}
      {...props}
    />,
  )
}

beforeEach(() => {
  api.getRouteBudget.mockReset()
})

afterEach(cleanup)

describe('RoutingOverviewTab бюджет маршрутов', () => {
  it('без данных о бюджете показывает сообщение сервера вместо пустого места', async () => {
    api.getRouteBudget.mockResolvedValue({ available: false, message: 'Нет данных о бюджете маршрутов: оценка не выполнялась' })

    renderTab()

    await screen.findByText('Нет данных о бюджете маршрутов: оценка не выполнялась')
  })

  it('задержанный ответ прежнего запроса не перекрывает ответ нового', async () => {
    const first = deferred<RouteBudgetInfo>()
    const second = deferred<RouteBudgetInfo>()
    api.getRouteBudget.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)

    const view = renderTab({ budgetVersion: 'v1' })
    await waitFor(() => expect(api.getRouteBudget).toHaveBeenCalledTimes(1))

    view.rerender(
      <RoutingOverviewTab
        data={data}
        antifilter={null}
        workflow={workflow}
        nodeId={1}
        budgetVersion="v2"
      />,
    )
    await waitFor(() => expect(api.getRouteBudget).toHaveBeenCalledTimes(2))

    await act(async () => {
      second.resolve(budget(222))
    })
    await act(async () => {
      first.resolve(budget(111))
    })

    expect(screen.queryByText(/на узле 222 из 300/)).toBeTruthy()
    expect(screen.queryByText(/111/)).toBeNull()
  })

  it('смена узла перезапрашивает бюджет и отбрасывает ответ прежнего узла', async () => {
    const onOldNode = deferred<RouteBudgetInfo>()
    const onNewNode = deferred<RouteBudgetInfo>()
    api.getRouteBudget.mockReturnValueOnce(onOldNode.promise).mockReturnValueOnce(onNewNode.promise)

    const view = renderTab({ nodeId: 1 })
    await waitFor(() => expect(api.getRouteBudget).toHaveBeenCalledTimes(1))

    view.rerender(
      <RoutingOverviewTab
        data={data}
        antifilter={null}
        workflow={workflow}
        nodeId={2}
        budgetVersion="v1"
      />,
    )
    await waitFor(() => expect(api.getRouteBudget).toHaveBeenCalledTimes(2))

    await act(async () => {
      onNewNode.resolve(budget(222))
    })
    await act(async () => {
      onOldNode.resolve(budget(111))
    })

    expect(screen.queryByText(/на узле 222 из 300/)).toBeTruthy()
    expect(screen.queryByText(/111/)).toBeNull()
  })

  it('ошибка бюджета остаётся на экране с «Повторить» и перезапрашивает', async () => {
    api.getRouteBudget
      .mockRejectedValueOnce(new Error('Агент узла не ответил'))
      .mockResolvedValueOnce(budget(10))

    renderTab()

    expect(await screen.findByText('Бюджет маршрутов OpenVPN недоступен')).toBeTruthy()
    expect(screen.getByText('Агент узла не ответил')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText(/на узле 10 из 300/)).toBeTruthy()
    expect(api.getRouteBudget).toHaveBeenCalledTimes(2)
  })
})

it('сбой одного файла не скрывает совпадения в других и не считается отсутствием адреса', async () => {
  const overview: RoutingOverview = {
    ...data,
    node_id: 7,
    providers: ['a', 'b'].map((name) => ({
      name, filename: name + '.txt', description: '', category: '', enabled: true, has_source: true, cidr_count: 1,
    })),
  }
  api.getRoutingOverview.mockResolvedValue(overview)
  api.getRoutingResultContent.mockResolvedValue({ content: '192.0.2.0/24' })
  api.getRoutingProviderContent.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ content: '192.0.2.0/25' })
  const view = render(<RouteDesk data={overview} onManage={vi.fn()} onToggle={vi.fn()} locked />)
  const input = screen.getByRole('textbox')
  fireEvent.change(input, { target: { value: '192.0.2.1' } })
  fireEvent.submit(input.closest('form')!)
  expect(await screen.findByText('192.0.2.0/25')).toBeTruthy()
  expect(screen.getByText('192.0.2.0/24')).toBeTruthy()
  expect(view.container.querySelectorAll('[data-incomplete="true"]')).toHaveLength(1)
  expect(view.container.querySelector('[data-incomplete="true"] strong')?.textContent).toBe('a')
})
