// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { VpnConfig } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  downloadConfigsExport: vi.fn(),
  getClientPolicies: vi.fn(),
  getConfigProfileFiles: vi.fn(),
  getConfigQuota: vi.fn(),
  getConfigs: vi.fn(),
  getBackgroundTask: vi.fn(),
  getEffectiveVisibleVpnProfiles: vi.fn(),
  getMonitoring: vi.fn(),
  importConfigsCsv: vi.fn(),
  syncConfigs: vi.fn(),
  downloadProfileFile: vi.fn(),
  getUnmanagedClients: vi.fn(async (): Promise<{ client_name: string; vpn_type: string }[]> => []),
  getUsers: vi.fn(),
}))

const auth = vi.hoisted(() => ({
  user: { id: 1, role: 'admin', username: 'admin' } as Record<string, unknown>,
}))
const nodeCtx = vi.hoisted(() => ({
  loading: false,
  activeNode: { id: 1, name: 'node-a', status: 'online', is_local: true },
}))
const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}))
const progress = vi.hoisted(() => ({
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
  withInline: async <T,>(fn: () => Promise<T>) => fn(),
  trackBackgroundTask: vi.fn(),
}))
const cards = vi.hoisted(() => ({ lastProps: null as Record<string, unknown> | null }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: nodeCtx.activeNode, loading: nodeCtx.loading }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))
vi.mock('@/components/NodeSelector', () => ({ NodeBadge: () => null }))
vi.mock('@/components/dashboard/CreateClientDialog', () => ({ default: () => null }))
vi.mock('@/components/dashboard/HaReplicaBanner', () => ({ default: () => null }))
vi.mock('@/components/dashboard/ConfigCardsSection', async () => {
  const React = await import('react')
  return {
    default: (props: Record<string, unknown>) => {
      cards.lastProps = props
      const configs = props.configs as unknown[]
      return React.createElement(
        'div',
        { 'data-testid': 'cards' },
        `${configs.length} cards ${props.filesLoading ? 'loading-files' : 'files-ready'}`,
      )
    },
  }
})

import DashboardPage from '@/pages/DashboardPage'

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

const OPENVPN_CONFIG: VpnConfig = {
  id: 1,
  client_name: 'ivan',
  vpn_type: 'openvpn',
  owner_id: 1,
  created_at: '2026-01-01T00:00:00',
  updated_at: '2026-01-01T00:00:00',
  profile_files: [],
}

const VISIBILITY_POLICY = {
  routes: [],
  protocols: ['openvpn'],
  openvpn_groups: ['GROUP_UDP\\TCP'],
  awg2_tunnel_only: true,
}

const MONITORING_OVERVIEW = {
  services: [],
  openvpn_clients: [],
  wireguard_peers: [],
  amneziawg2_peers: [],
  timestamp: '2026-01-01T00:00:00',
  node_id: 1,
  node_name: 'node-a',
  server_ip: '10.0.0.2',
  nodes_summary: [],
  far: false,
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (err: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <DashboardPage />
    </MemoryRouter>,
  )
}

function changeTrafficPeriod(period: string) {
  if (!cards.lastProps) throw new Error('ConfigCardsSection is not rendered')
  const handler = cards.lastProps.onTrafficPeriodChange as (period: string) => void
  handler(period)
}

beforeEach(() => {
  window.localStorage.clear()
  auth.user = { id: 1, role: 'admin', username: 'admin' }
  api.downloadConfigsExport.mockReset()
  api.getClientPolicies.mockReset()
  api.getClientPolicies.mockResolvedValue({})
  api.getConfigProfileFiles.mockReset()
  api.getConfigProfileFiles.mockResolvedValue({})
  api.getConfigQuota.mockReset()
  api.getConfigQuota.mockResolvedValue({
    used: 0,
    limit: 5,
    remaining: 5,
    unlimited: false,
    subscription_expired: false,
    can_create: true,
  })
  api.getConfigs.mockReset()
  api.getConfigs.mockResolvedValue([OPENVPN_CONFIG])
  api.getBackgroundTask.mockReset()
  api.getEffectiveVisibleVpnProfiles.mockReset()
  api.getEffectiveVisibleVpnProfiles.mockResolvedValue({
    policy: VISIBILITY_POLICY,
    inherited: false,
  })
  api.getMonitoring.mockReset()
  api.getMonitoring.mockResolvedValue(MONITORING_OVERVIEW)
  api.importConfigsCsv.mockReset()
  api.syncConfigs.mockReset()
  api.getUsers.mockReset()
  api.getUsers.mockResolvedValue([])
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  notif.info.mockReset()
  cards.lastProps = null
})

afterEach(() => {
  cleanup()
})

describe('DashboardPage гонки периода трафика', () => {
  it('переключение периода не отменяет текущую загрузку и запрашивает политики за новый период', async () => {
    renderPage()
    await waitFor(() =>
      expect(screen.getByTestId('cards').textContent).toContain('1 cards'),
    )
    await waitFor(() => expect(api.getClientPolicies).toHaveBeenCalledWith('ivan', '30'))
    api.getClientPolicies.mockClear()

    const configsDeferred = deferred<VpnConfig[]>()
    api.getConfigs.mockReturnValueOnce(configsDeferred.promise)
    await act(async () => {
      if (!cards.lastProps) throw new Error('ConfigCardsSection is not rendered')
      const refresh = cards.lastProps.onRefresh as () => Promise<void>
      void refresh()
    })
    await waitFor(() => expect(api.getConfigs).toHaveBeenCalledTimes(2))

    await act(async () => {
      changeTrafficPeriod('7')
    })
    await act(async () => {
      configsDeferred.resolve([OPENVPN_CONFIG])
    })

    await waitFor(() => expect(api.getClientPolicies).toHaveBeenCalledWith('ivan', '7'))
  })

  it('смена периода не оставляет вечный скелетон файлов профилей', async () => {
    const filesDeferred = deferred<Record<string, VpnConfig['profile_files']>>()
    api.getConfigProfileFiles.mockReturnValueOnce(filesDeferred.promise)
    renderPage()
    await waitFor(() => expect(api.getConfigProfileFiles).toHaveBeenCalled())
    expect(screen.getByTestId('cards').textContent).toContain('loading-files')

    await act(async () => {
      changeTrafficPeriod('7')
    })
    await act(async () => {
      filesDeferred.resolve({})
    })

    await waitFor(() => expect(screen.getByTestId('cards').textContent).toContain('files-ready'))
  })

  it('ошибка смены периода возвращает прежний период', async () => {
    api.getClientPolicies
      .mockResolvedValueOnce({})
      .mockRejectedValueOnce(new api.ApiError('Ошибка трафика'))
    renderPage()
    await waitFor(() =>
      expect(screen.getByTestId('cards').textContent).toContain('1 cards'),
    )
    await waitFor(() => expect(api.getClientPolicies).toHaveBeenCalledTimes(1))

    await act(async () => {
      changeTrafficPeriod('7')
    })

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Ошибка трафика'))
    await waitFor(() => {
      if (!cards.lastProps) throw new Error('ConfigCardsSection is not rendered')
      expect(cards.lastProps.trafficPeriod).toBe('30')
    })
  })
})

describe('DashboardPage ошибки вспомогательных загрузок', () => {
  it('показывает ошибку политик вместо молчаливого пустого состояния', async () => {
    api.getClientPolicies.mockRejectedValueOnce(new api.ApiError('Политики недоступны'))
    renderPage()

    await waitFor(() => expect(cards.lastProps?.policiesError).toBeTruthy())
    expect(notif.error).toHaveBeenCalledWith('Политики недоступны')
  })

  it.each([
    {
      name: 'загрузки видимости профилей',
      reject: () =>
        api.getEffectiveVisibleVpnProfiles.mockRejectedValueOnce(new api.ApiError('Видимость недоступна')),
      message: 'Видимость недоступна',
    },
    {
      name: 'проверки квоты',
      reject: () => api.getConfigQuota.mockRejectedValueOnce(new api.ApiError('Квота недоступна')),
      message: 'Квота недоступна',
    },
  ])('блокирует создание при ошибке $name и сообщает об этом', async ({ reject, message }) => {
    auth.user = { id: 2, role: 'user', username: 'user', can_manage_configs: false }
    api.getConfigs.mockResolvedValueOnce([])
    reject()
    renderPage()

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith(message))
    expect(screen.queryByRole('button', { name: /Новый клиент/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Создать клиента/ })).toBeNull()
  })

  it('сообщает об ошибке загрузки списка владельцев', async () => {
    api.getUsers.mockRejectedValueOnce(new api.ApiError('Пользователи недоступны'))
    renderPage()

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Пользователи недоступны'))
  })
})

describe('DashboardPage причины запрета создания', () => {
  it('показывает отключение администратором вместо предупреждения о квоте', async () => {
    auth.user = { id: 2, role: 'user', username: 'user', can_manage_configs: false }
    api.getConfigs.mockResolvedValueOnce([])
    api.getConfigQuota.mockResolvedValueOnce({
      used: 1,
      limit: 5,
      remaining: 4,
      unlimited: false,
      subscription_expired: false,
      can_create: false,
    })
    renderPage()

    expect(await screen.findByText('Создание отключено')).toBeTruthy()
    expect(screen.queryByText(/Удалите конфиг или обратитесь/)).toBeNull()
  })
})

describe('DashboardPage импорт CSV', () => {
  it('частичный импорт показывается предупреждением с неудачными строками', async () => {
    api.importConfigsCsv.mockResolvedValueOnce({
      success: true,
      async: false,
      message: 'Импорт CSV: 2/3, ошибок: 1',
      result: {
        total: 3,
        succeeded: [{ ok: true }, { ok: true }],
        failed: [{ line: '3', client_name: 'ivan', error: 'уже существует' }],
      },
    })
    const view = renderPage()
    await waitFor(() => expect(api.getConfigs).toHaveBeenCalled())
    const input = view.container.querySelector('input[type="file"]') as HTMLInputElement
    expect(input).toBeTruthy()

    fireEvent.change(input, {
      target: { files: [new File(['client_name,vpn_type\nivan,openvpn\n'], 'clients.csv', { type: 'text/csv' })] },
    })

    await waitFor(() => expect(api.importConfigsCsv).toHaveBeenCalled())
    await waitFor(() => expect(notif.warning).toHaveBeenCalled())
    const warningMessage = notif.warning.mock.calls[0][0] as string
    expect(warningMessage).toContain('ivan')
    expect(warningMessage).toContain('уже существует')
    expect(notif.success).not.toHaveBeenCalled()
  })
})

describe('DashboardPage и медленный мониторинг', () => {
  it('показывает клиентов и грузит файлы, не дожидаясь опроса узлов', async () => {
    api.getMonitoring.mockReturnValueOnce(new Promise(() => {}))
    renderPage()

    await waitFor(() => expect(screen.getByTestId('cards').textContent).toContain('1 cards'))
    expect(api.getConfigProfileFiles).toHaveBeenCalledTimes(1)
  })
})

describe('DashboardPage синхронизация', () => {
  it('показывает клиентов узла, которых нет в панели', async () => {
    api.getUnmanagedClients.mockResolvedValueOnce([{ client_name: 'ghost', vpn_type: 'openvpn' }])
    renderPage()

    expect(await screen.findByText(/ghost/)).toBeTruthy()
  })

  it('удаляет клиентов из панели только после подтверждения', async () => {
    const refusal = Object.assign(new api.ApiError('На узле нет клиентов'), {
      status: 409,
      payload: { code: 'sync_removes_clients', count: 2 },
    })
    api.syncConfigs.mockRejectedValueOnce(refusal).mockResolvedValueOnce({ message: 'Синхронизация: удалено 2' })
    renderPage()
    await waitFor(() => expect(api.getConfigs).toHaveBeenCalled())

    fireEvent.keyDown(screen.getByRole('button', { name: /Действия со списком/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: /Синхр/ }))
    const confirmButton = await screen.findByRole('button', { name: /Удалить \(2\)/ })
    expect(api.syncConfigs).toHaveBeenCalledTimes(1)

    fireEvent.click(confirmButton)
    await waitFor(() => expect(api.syncConfigs).toHaveBeenLastCalledWith(2))
    expect(notif.error).not.toHaveBeenCalled()
  })
})
