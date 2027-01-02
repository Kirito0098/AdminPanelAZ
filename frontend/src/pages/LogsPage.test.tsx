// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LogsPage from '@/pages/LogsPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getOpenVpnEvents: vi.fn<() => Promise<unknown>>(),
  getOpenVpnSockets: vi.fn<() => Promise<unknown>>(),
  getActionLogs: vi.fn<() => Promise<unknown[]>>(),
  downloadActionLogsExport: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const progress = vi.hoisted(() => ({ startGlobal: vi.fn(), doneGlobal: vi.fn() }))
const feats = vi.hoisted(() => ({ actionLogs: false }))
const nodeCtx = vi.hoisted(() => ({
  loading: false,
  nodes: [],
  activeNode: { id: 1, name: 'node-a', status: 'online', is_local: true },
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: (key: string) => key === 'logs_dashboard' || (key === 'action_logs' && feats.actionLogs),
  }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/context/NotificationCenterContext', () => ({
  useNotificationCenter: () => ({ counts: { unread: 0 } }),
}))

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
Element.prototype.scrollIntoView = vi.fn()

const NODE_A = { id: 1, name: 'node-a', status: 'online', is_local: true }
const NODE_B = { id: 2, name: 'node-b', status: 'online', is_local: false }

function eventsFor(marker: string) {
  return {
    profiles: [
      {
        profile: 'antizapret',
        exists: true,
        source_name: 'antizapret.sock',
        line_count: 1,
        recent_lines: [`2026-12-16 10:00:00 INFO ${marker}`],
      },
    ],
    timestamp: '2026-12-16T10:00:01',
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function renderPage(path = '/monitoring?log=openvpn-events') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <LogsPage />
    </MemoryRouter>,
  )
}

function stubHttpDirectClipboard() {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
  Object.defineProperty(document, 'execCommand', { configurable: true, value: vi.fn(() => true) })
}

beforeEach(() => {
  feats.actionLogs = false
  nodeCtx.loading = false
  nodeCtx.activeNode = NODE_A
  api.getOpenVpnEvents.mockReset()
  api.getOpenVpnSockets.mockReset().mockResolvedValue({ sockets: [], timestamp: null })
  api.getActionLogs.mockReset().mockResolvedValue([])
  api.downloadActionLogsExport.mockReset()
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  progress.startGlobal.mockReset()
  progress.doneGlobal.mockReset()
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('LogsPage copy via HTTP direct', () => {
  beforeEach(() => {
    stubHttpDirectClipboard()
    api.getOpenVpnEvents.mockResolvedValue(eventsFor('client connected'))
  })

  afterEach(() => {
    Reflect.deleteProperty(window, 'isSecureContext')
    Reflect.deleteProperty(navigator, 'clipboard')
    Reflect.deleteProperty(document, 'execCommand')
  })

  it('falls back to execCommand and reports copied logs', async () => {
    renderPage('/monitoring?tab=log')

    const copyButton = await screen.findByLabelText('Копировать логи')
    fireEvent.click(copyButton)

    await waitFor(() => expect(notif.success).toHaveBeenCalledTimes(1))
    expect(notif.error).not.toHaveBeenCalled()
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })
})

describe('LogsPage смена активного узла', () => {
  it('отбирает только перезапуски точной службы на узле из ссылки', async () => {
    api.getActionLogs.mockResolvedValue([
      ['matched', 'service=wg-quick@vpn node_id=2'],
      ['other-node', 'service=wg-quick@vpn node_id=20'],
      ['other-unit', 'service=wg-quick@vpn2 node_id=2'],
      ['legacy-entry', 'service=wg-quick@vpn'],
    ].map(([username, details], id) => ({
      id, username, details, action: 'settings_restart_service', created_at: '2026-12-17T10:00:00',
    })))
    renderPage('/monitoring?tab=logs&log=actions&node=2&service=wg-quick%40vpn')
    expect(await screen.findAllByText('matched')).not.toHaveLength(0)
    expect(screen.queryAllByText(/other-node|other-unit|legacy-entry/)).toHaveLength(0)
  })

  beforeEach(() => {
    feats.actionLogs = true
    nodeCtx.activeNode = NODE_A
  })

  it('сбрасывает события прежнего узла и показывает ошибку нового', async () => {
    const eventsB = deferred<unknown>()
    api.getOpenVpnEvents.mockResolvedValueOnce(eventsFor('node-a-marker'))
    api.getOpenVpnEvents.mockReturnValueOnce(eventsB.promise)

    const view = renderPage()
    expect(await screen.findByText(/node-a-marker/)).toBeTruthy()
    await waitFor(() => expect(api.getActionLogs).toHaveBeenCalledTimes(1))

    nodeCtx.activeNode = NODE_B
    view.rerender(
      <MemoryRouter initialEntries={['/monitoring?log=openvpn-events']}>
        <LogsPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(api.getOpenVpnEvents).toHaveBeenCalledTimes(2))

    expect(screen.queryByText(/node-a-marker/)).toBeNull()
    expect(screen.getByText('Загрузка логов...')).toBeTruthy()

    await act(async () => {
      eventsB.reject(new api.ApiError('Узел недоступен'))
    })

    expect(await screen.findByText('Логи недоступны')).toBeTruthy()
    expect(screen.getByText('Узел недоступен')).toBeTruthy()
    expect(screen.queryByText(/node-a-marker/)).toBeNull()
  })

  it('в embedded-режиме показывает автообновление, кнопку обновления и время событий', async () => {
    api.getOpenVpnEvents.mockResolvedValue(eventsFor('embedded-controls-marker'))

    renderPage()
    expect(await screen.findByText(/embedded-controls-marker/)).toBeTruthy()
    expect(await screen.findByText(/обновлено/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /Авто/ })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Обновить/ }))

    await waitFor(() => expect(api.getOpenVpnEvents).toHaveBeenCalledTimes(2))
  })

  it('перезагружает журнал действий для нового узла и не опрашивает закрытую вкладку сокетов', async () => {
    api.getOpenVpnEvents
      .mockResolvedValueOnce(eventsFor('node-a-marker'))
      .mockResolvedValueOnce(eventsFor('node-b-marker'))
    api.getActionLogs
      .mockResolvedValueOnce([
        { id: 1, username: 'admin', action: 'user_update', details: 'node-a-action', created_at: '2026-12-16T10:00:00' },
      ])
      .mockResolvedValueOnce([
        { id: 2, username: 'admin', action: 'user_update', details: 'node-b-action', created_at: '2026-12-16T10:05:00' },
      ])

    const view = renderPage()
    expect(await screen.findByText(/node-a-marker/)).toBeTruthy()
    await waitFor(() => expect(api.getActionLogs).toHaveBeenCalledTimes(1))

    nodeCtx.activeNode = NODE_B
    view.rerender(
      <MemoryRouter initialEntries={['/monitoring?log=openvpn-events']}>
        <LogsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText(/node-b-marker/)).toBeTruthy()
    await waitFor(() => expect(api.getActionLogs).toHaveBeenCalledTimes(2))
    expect(api.getOpenVpnSockets).not.toHaveBeenCalled()
    expect(screen.queryByText(/node-a-marker/)).toBeNull()
  })

  it('недоступный узел не закрывает журнал действий', async () => {
    api.getOpenVpnEvents.mockRejectedValue(new api.ApiError('Узел недоступен'))
    api.getActionLogs.mockResolvedValue([
      { id: 1, username: 'admin', action: 'user_update', details: 'who-did-it', created_at: '2026-12-16T10:00:00' },
    ])

    renderPage()
    expect(await screen.findByText('Узел недоступен')).toBeTruthy()

    fireEvent.mouseDown(screen.getByRole('tab', { name: /Действия/ }))
    expect((await screen.findAllByText(/who-did-it/)).length).toBeGreaterThan(0)
  })
})
