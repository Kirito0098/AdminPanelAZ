// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LogsPage from '@/pages/LogsPage'

const api = vi.hoisted(() => ({
  getOpenVpnEvents: vi.fn(async () => ({
    profiles: [
      {
        profile: 'antizapret',
        exists: true,
        source_name: 'antizapret.sock',
        line_count: 2,
        recent_lines: ['2026-12-16 10:00:00 INFO client connected', '2026-12-16 10:00:01 INFO ok'],
      },
    ],
    timestamp: '2026-12-16T10:00:01',
  })),
  getOpenVpnSockets: vi.fn(async () => ({ sockets: [], timestamp: null })),
  getActionLogs: vi.fn(async () => []),
  downloadActionLogsExport: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const progress = vi.hoisted(() => ({ startGlobal: vi.fn(), doneGlobal: vi.fn() }))
const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: { id: 1, name: 'node-a', status: 'online', is_local: true },
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: (key: string) => key === 'logs_dashboard' }),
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

function stubHttpDirectClipboard() {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
  Object.defineProperty(document, 'execCommand', { configurable: true, value: vi.fn(() => true) })
}

beforeEach(() => {
  stubHttpDirectClipboard()
})

afterEach(() => {
  cleanup()
  Reflect.deleteProperty(window, 'isSecureContext')
  Reflect.deleteProperty(navigator, 'clipboard')
  Reflect.deleteProperty(document, 'execCommand')
  vi.clearAllMocks()
})

describe('LogsPage copy via HTTP direct', () => {
  it('falls back to execCommand and reports copied logs', async () => {
    render(
      <MemoryRouter initialEntries={['/monitoring?tab=log']}>
        <LogsPage embedded />
      </MemoryRouter>,
    )

    const copyButton = await screen.findByLabelText('Копировать логи')
    fireEvent.click(copyButton)

    await waitFor(() => {
      expect(notif.success).toHaveBeenCalledWith('Логи скопированы в буфер обмена')
    })
    expect(notif.error).not.toHaveBeenCalled()
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })
})
