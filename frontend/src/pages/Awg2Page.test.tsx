// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Awg2Page from '@/pages/Awg2Page'
import type { Awg2HealthResponse, Awg2RoutesRefreshResponse } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 0) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getAwg2Health: vi.fn<() => Promise<unknown>>(),
  getAwg2Status: vi.fn<() => Promise<unknown>>(),
  refreshAwg2ClientRoutes: vi.fn<() => Promise<unknown>>(),
}))

const auth = vi.hoisted(() => ({ role: 'admin' }))
const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: null as { id: number; name: string; status: string; is_local: boolean } | null,
}))
const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, loading: nodeCtx.loading }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))
vi.mock('@/components/awg2/Awg2Hero', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2OverviewCards', () => ({
  default: ({ status }: { status: unknown }) => (
    <div data-testid="overview" data-status={status ? 'loaded' : 'missing'} />
  ),
}))
vi.mock('@/components/awg2/ObfuscationTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/BackupTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2HelpStub', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2InstallPrompt', () => ({ default: () => null }))
vi.mock('@/components/dashboard/HaReplicaBanner', () => ({ default: () => null }))

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: true }

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (err: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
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
      <Awg2Page />
    </MemoryRouter>,
  )
}

function rerenderPage(view: ReturnType<typeof render>) {
  view.rerender(
    <MemoryRouter>
      <Awg2Page />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  auth.role = 'admin'
  nodeCtx.loading = false
  nodeCtx.activeNode = NODE_A
  api.getAwg2Health.mockReset()
  api.getAwg2Status.mockReset().mockResolvedValue({ installed: true })
  api.refreshAwg2ClientRoutes.mockReset()
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  notif.info.mockReset()
  progress.trackBackgroundTask.mockReset()
})

afterEach(() => {
  cleanup()
  nodeCtx.activeNode = null
})

describe('Awg2Page: роль', () => {
  it('не-администратор получает редирект на главную и не делает admin-запросов', async () => {
    auth.role = 'user'
    render(
      <MemoryRouter initialEntries={['/protocols/awg2']}>
        <Routes>
          <Route path="/protocols/awg2" element={<Awg2Page />} />
          <Route path="/" element={<div>home</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getAwg2Health).not.toHaveBeenCalled()
  })
})

describe('Awg2Page: ошибка статуса слоя', () => {
  it('показывает предупреждение, если статус не получен после успешного health', async () => {
    api.getAwg2Health.mockResolvedValue({ installed: true })
    api.getAwg2Status.mockRejectedValue(new Error('Агент узла недоступен'))
    renderPage()

    expect(await screen.findByText('Не удалось получить статус слоя')).toBeTruthy()
    expect(screen.getByText('Агент узла недоступен')).toBeTruthy()
    expect(screen.queryByText('Ошибка загрузки')).toBeNull()
  })

  it('при 409 перечитывает health, а не оставляет статус без объяснения', async () => {
    api.getAwg2Health
      .mockResolvedValueOnce({ installed: true })
      .mockResolvedValueOnce({ installed: false })
    api.getAwg2Status.mockRejectedValue(new api.ApiError('AZ-AWG2 не установлен', 409))
    renderPage()

    await waitFor(() => expect(api.getAwg2Health).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText('Не удалось получить статус слоя')).toBeNull())
  })
})

describe('Awg2Page смена активного узла', () => {
  it('ответ health прежнего узла не делает слой «установленным» для нового узла', async () => {
    const healthA = deferred<Awg2HealthResponse>()
    const healthB = deferred<Awg2HealthResponse>()
    api.getAwg2Health.mockReturnValueOnce(healthA.promise).mockReturnValueOnce(healthB.promise)

    const view = renderPage()
    await waitFor(() => expect(api.getAwg2Health).toHaveBeenCalledTimes(1))

    nodeCtx.activeNode = NODE_B
    rerenderPage(view)
    await waitFor(() => expect(api.getAwg2Health).toHaveBeenCalledTimes(2))

    await act(async () => {
      healthB.resolve({ installed: false })
    })
    await act(async () => {
      healthA.resolve({ installed: true })
    })

    expect(screen.queryByText('Данные активного узла')).toBeNull()
    expect(screen.queryByText('Обфускация')).toBeNull()
  })

  it('вкладка «Маршруты» перезапрашивает dry-run для нового узла и не показывает клиентов прежнего', async () => {
    api.getAwg2Health.mockResolvedValue({ installed: true } satisfies Awg2HealthResponse)

    function routesFor(name: string): Awg2RoutesRefreshResponse {
      return {
        dry_run: true,
        routes: ['1.1.1.0/24'],
        clients: [{ name, changed: true, added: [], removed: [] }],
        summary: { total: 2, updated: 1, unchanged: 1, failed: 0 },
      }
    }
    let routesCall = 0
    api.refreshAwg2ClientRoutes.mockImplementation(async () => {
      routesCall += 1
      return routesFor(routesCall === 1 ? 'client-a' : 'client-b')
    })

    const view = renderPage()
    await screen.findByText('Обфускация')

    const routesTab = screen.getByRole('tab', { name: /Маршруты/ })
    fireEvent.mouseDown(routesTab, { button: 0, ctrlKey: false, metaKey: false, shiftKey: false })
    fireEvent.click(routesTab)
    await screen.findByText('client-a')
    await waitFor(() => expect(api.refreshAwg2ClientRoutes).toHaveBeenCalledTimes(1))

    nodeCtx.activeNode = NODE_B
    rerenderPage(view)

    await screen.findByText('client-b')
    expect(screen.queryByText('client-a')).toBeNull()
  })
})
