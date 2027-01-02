// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SecurityTab from './SecurityTab'
import type { ScannerBan, SecuritySettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getSecuritySettings: vi.fn(),
  updateSecuritySettings: vi.fn(),
  getScannerBans: vi.fn(async () => ({ active_bans: [] as ScannerBan[] })),
  getClientIp: vi.fn(async () => ({ client_ip: '203.0.113.5', allowed: true })),
  getActiveWebSessions: vi.fn(async () => []),
  getEventWebhookSettings: vi.fn(async () => null),
  getAuditStreamSettings: vi.fn(async () => null),
  updateEventWebhookSettings: vi.fn(),
  updateAuditStreamSettings: vi.fn(),
  testAuditStream: vi.fn(),
  getSecretsRotationCatalog: vi.fn(async () => []),
  previewSecretsRotation: vi.fn(),
  applySecretsRotation: vi.fn(),
  addTempWhitelist: vi.fn(),
  removeTempWhitelist: vi.fn(),
  clearScannerBans: vi.fn(),
  revokeActiveWebSession: vi.fn(),
  unbanScannerIp: vi.fn(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => Promise<void> | void }) => {
      void options.onConfirm?.()
    },
    dialogProps: { open: false },
  }),
}))

const baseSettings: SecuritySettings = {
  ip_restriction_enabled: false,
  allowed_ips: [],
  whitelist_firewall: false,
  whitelist_firewall_applicable: false,
  whitelist_firewall_active: false,
  firewall_tools_ready: false,
  firewall_tools_detail: '',
  block_scanners: false,
  scanner_max_attempts: 5,
  scanner_ban_seconds: 3600,
  scanner_window_seconds: 60,
  block_ip_blocked_dwell: false,
  ip_blocked_dwell_seconds: 120,
  temp_whitelist: [],
  public_download_enabled: false,
  portal_domain: '',
  portal_title: '',
  portal_link_ttl_days: 30,
  ip_restriction_ineffective: false,
}

beforeEach(() => {
  api.getSecuritySettings.mockResolvedValue({ ...baseSettings })
  api.updateSecuritySettings.mockResolvedValue({ ...baseSettings })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('SecurityTab IP allowlist', () => {
  it('updates comments without rewriting access rules', async () => {
    const ip = '192.0.2.1'
    const initial = { ...baseSettings, allowed_ips: [ip], allowed_ip_notes: { [ip]: 'old' } }
    api.getSecuritySettings.mockResolvedValue(initial)
    api.updateSecuritySettings.mockResolvedValue({ ...initial, allowed_ip_notes: { [ip]: 'new' } })
    render(<SecurityTab />)
    fireEvent.change(await screen.findByDisplayValue('old'), { target: { value: 'new' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(api.updateSecuritySettings).toHaveBeenCalledWith({ allowed_ip_notes: { [ip]: 'new' } }))
  })

  it('blocks saving when an entry is not an IP or subnet', async () => {
    api.getSecuritySettings.mockResolvedValue({
      ...baseSettings,
      ip_restriction_enabled: true,
      allowed_ips: ['10.0.0.0/8'],
    })
    render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.0.0.0/8, мусор' } })

    const saveButton = screen.getAllByRole('button', { name: 'Сохранить' })[0]
    expect((saveButton as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(saveButton)

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
  })

  it('does not save another setting while the list has an invalid line', async () => {
    api.getSecuritySettings.mockResolvedValue({
      ...baseSettings,
      ip_restriction_enabled: true,
      allowed_ips: ['10.0.0.0/8'],
    })
    const { rerender } = render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.0.0.0/8, мусор' } })
    rerender(<SecurityTab part="protection" />)
    fireEvent.click(screen.getByLabelText('Блокировать адреса, которые продолжают обращаться к закрытой панели'))

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
  })

  it('keeps a server-valid netmask form when enabling the restriction', async () => {
    render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.0.0.0/255.255.255.0' } })
    fireEvent.click(screen.getByLabelText('Разрешать вход только с указанных IP-адресов'))

    await waitFor(() =>
      expect(api.updateSecuritySettings).toHaveBeenCalledWith({
        ip_restriction_enabled: true,
        allowed_ips: ['10.0.0.0/255.255.255.0'],
      }),
    )
  })

  it('rejects an IPv6 zone id when enabling the restriction', async () => {
    render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: 'fe80::1%eth0' } })
    fireEvent.click(screen.getByLabelText('Разрешать вход только с указанных IP-адресов'))

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
  })

  it('does not enable the restriction with an empty list', async () => {
    render(<SecurityTab />)

    const toggle = await screen.findByLabelText('Разрешать вход только с указанных IP-адресов')
    fireEvent.click(toggle)

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
    expect(toggle.getAttribute('aria-checked')).toBe('false')
  })

  it('saves the typed list together with enabling the restriction', async () => {
    render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.0.0.0/8, 203.0.113.10' } })
    fireEvent.click(screen.getByLabelText('Разрешать вход только с указанных IP-адресов'))

    await waitFor(() =>
      expect(api.updateSecuritySettings).toHaveBeenCalledWith({
        ip_restriction_enabled: true,
        allowed_ips: ['10.0.0.0/8', '203.0.113.10'],
      }),
    )
  })

  it('says honestly that a legacy enabled-empty state does not restrict anyone', async () => {
    api.getSecuritySettings.mockResolvedValue({
      ...baseSettings,
      ip_restriction_enabled: true,
      allowed_ips: [],
      ip_restriction_ineffective: true,
    })
    render(<SecurityTab />)

    expect(await screen.findByText('Ограничение по IP не действует')).toBeTruthy()
    expect(screen.getByText(/Переключатель включён/)).toBeTruthy()
  })

  it('shows no warning when the enabled restriction has addresses', async () => {
    api.getSecuritySettings.mockResolvedValue({
      ...baseSettings,
      ip_restriction_enabled: true,
      allowed_ips: ['10.0.0.0/8'],
    })
    render(<SecurityTab />)

    await screen.findByLabelText('Разрешённые адреса')
    expect(screen.queryByText('Ограничение по IP не действует')).toBeNull()
  })
})

describe('SecurityTab toggle rollback and audit stream test', () => {
  it('сохраняет лимиты без отправки черновика адресов с другой вкладки', async () => {
    const settings = {
      ...baseSettings,
      block_scanners: true,
      ip_restriction_enabled: true,
      allowed_ips: ['10.0.0.0/8'],
    }
    api.getSecuritySettings.mockResolvedValue(settings)
    api.updateSecuritySettings.mockResolvedValue({ ...settings, scanner_max_attempts: 9 })
    const { rerender } = render(<SecurityTab />)
    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '192.0.2.0/24' } })
    rerender(<SecurityTab part="protection" />)
    fireEvent.change(await screen.findByDisplayValue('5'), { target: { value: '9' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(api.updateSecuritySettings).toHaveBeenCalledWith({ scanner_max_attempts: 9 }))
    rerender(<SecurityTab />)
    expect(await screen.findByDisplayValue('192.0.2.0/24')).toBeTruthy()
  })

  it('keeps typed scanner limits when a toggle next to them is saved', async () => {
    const enabled = { ...baseSettings, block_scanners: true, ip_restriction_enabled: true, allowed_ips: ['10.0.0.0/8'] }
    api.getSecuritySettings.mockResolvedValue(enabled)
    api.updateSecuritySettings.mockResolvedValue({ ...enabled, block_ip_blocked_dwell: true })
    render(<SecurityTab part="protection" />)

    fireEvent.change(await screen.findByLabelText('Отклонённых обращений'), { target: { value: '9' } })
    fireEvent.click(screen.getByLabelText('Блокировать «зависших» на странице отказа'))

    await screen.findByLabelText('Макс. время на странице блокировки, сек')
    await waitFor(() => expect(notif.success).toHaveBeenCalled())
    expect((screen.getByLabelText('Отклонённых обращений') as HTMLInputElement).value).toBe('9')
  })

  it('rolls an optimistic toggle back when the server rejects the patch', async () => {
    api.updateSecuritySettings.mockRejectedValue(new api.ApiError('403 Forbidden'))
    render(<SecurityTab part="protection" />)

    const toggle = await screen.findByLabelText('Блокировать адреса, которые продолжают обращаться к закрытой панели')
    fireEvent.click(toggle)

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'))
  })

  it('keeps the typed allowlist when a ban is lifted in another card', async () => {
    api.getScannerBans.mockResolvedValue({
      active_bans: [{ ip: '198.51.100.7', remaining_seconds: 120, long_term: false, strikes: 2 }],
    } as never)
    const { rerender } = render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.9.8.0/24' } })
    rerender(<SecurityTab part="activity" />)
    fireEvent.click(await screen.findByRole('button', { name: /Разблок/ }))

    await waitFor(() => expect(api.unbanScannerIp).toHaveBeenCalledWith('198.51.100.7'))
    rerender(<SecurityTab />)
    expect((screen.getByLabelText('Разрешённые адреса') as HTMLInputElement).value).toBe('10.9.8.0/24')
  })

  it('saves the audit stream form before sending a test event and does not print raw JSON', async () => {
    api.getAuditStreamSettings.mockResolvedValue({
      enabled: true,
      mode: 'http',
      http_url: 'https://old.example.com/ingest',
      secret_configured: false,
      syslog_host: '',
      syslog_port: 514,
      syslog_protocol: 'udp',
      format: 'json',
    } as never)
    api.updateAuditStreamSettings.mockResolvedValue({
      enabled: true,
      mode: 'http',
      http_url: 'https://new.example.com/ingest',
      secret_configured: false,
      syslog_host: '',
      syslog_port: 514,
      syslog_protocol: 'udp',
      format: 'json',
    })
    api.testAuditStream.mockResolvedValue({ results: { http: 'ok' } })
    render(<SecurityTab part="integrations" />)

    const url = await screen.findByLabelText('HTTP URL')
    fireEvent.change(url, { target: { value: 'https://new.example.com/ingest' } })
    fireEvent.click(screen.getByRole('button', { name: 'Тестовое событие' }))

    await waitFor(() => expect(api.testAuditStream).toHaveBeenCalled())
    expect(api.updateAuditStreamSettings).toHaveBeenCalledWith(
      expect.objectContaining({ http_url: 'https://new.example.com/ingest', enabled: true }),
    )
    expect(notif.success).toHaveBeenCalledWith(expect.stringContaining('http: ok'))
    expect(notif.success).not.toHaveBeenCalledWith(expect.stringContaining('{"results"'))
  })
})

describe('SecurityTab load failure', () => {
  it('keeps the reason on screen and reloads on retry instead of rendering nothing', async () => {
    api.getSecuritySettings.mockRejectedValueOnce(new api.ApiError('Сервис недоступен'))
    render(<SecurityTab />)

    expect(await screen.findByText('Сервис недоступен')).toBeTruthy()
    expect(screen.queryByLabelText('Разрешённые адреса')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByLabelText('Разрешённые адреса')).toBeTruthy()
  })
})

const activeSession = {
  session_id: 'sess-1',
  username: 'root',
  remote_addr: '203.0.113.5',
  user_agent: 'Mozilla/5.0',
  created_at: '2026-12-17T00:00:00Z',
  last_seen_at: '2026-12-17T00:01:00Z',
  is_current: true,
}

const activeBan = {
  ip: '198.51.100.7',
  remaining_seconds: 120,
  long_term: false,
  strikes: 2,
}

describe('SecurityTab partial block failures', () => {
  it('shows the reason and a retry instead of an empty session list when the request fails', async () => {
    api.getActiveWebSessions.mockRejectedValueOnce(new api.ApiError('Сессии недоступны'))
    render(<SecurityTab part="activity" />)

    expect(await screen.findByText('Не удалось загрузить активные сессии')).toBeTruthy()
    expect(screen.getByText('Сессии недоступны')).toBeTruthy()
    expect(screen.queryByText('Нет активных сессий')).toBeNull()

    api.getActiveWebSessions.mockResolvedValueOnce([activeSession] as never)
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('root')).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить активные сессии')).toBeNull()
  })

  it('shows load errors for integrations instead of disabled-looking toggles', async () => {
    api.getEventWebhookSettings.mockRejectedValueOnce(new api.ApiError('Webhook недоступен'))
    api.getAuditStreamSettings.mockRejectedValueOnce(new api.ApiError('Журнал недоступен'))
    render(<SecurityTab part="integrations" />)

    expect(await screen.findByText('Не удалось загрузить настройки уведомлений')).toBeTruthy()
    expect(screen.getByText('Webhook недоступен')).toBeTruthy()
    expect(screen.getByText('Не удалось загрузить настройки журнала')).toBeTruthy()
    expect(screen.getByText('Журнал недоступен')).toBeTruthy()
    expect(screen.queryByText('Отправлять события на внешний URL')).toBeNull()
    expect(screen.queryByText('Пересылать журнал действий')).toBeNull()

    api.getEventWebhookSettings.mockResolvedValueOnce({
      url: 'https://example.com/hooks/adminpanel',
      secret_configured: false,
      enabled: true,
      events: [],
    } as never)
    fireEvent.click(screen.getAllByRole('button', { name: 'Повторить' })[0])
    expect(await screen.findByText('Отправлять события на внешний URL')).toBeTruthy()
  })
})

describe('SecurityTab reload failures', () => {
  it('reports a failed ban refresh after unbanning instead of swallowing it', async () => {
    api.getScannerBans
      .mockResolvedValueOnce({ active_bans: [activeBan] } as never)
      .mockRejectedValueOnce(new api.ApiError('Баны недоступны'))
    render(<SecurityTab part="activity" />)

    fireEvent.click(await screen.findByRole('button', { name: /Разблок/ }))

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Баны недоступны'))
    expect(await screen.findByText('Не удалось загрузить активные блокировки')).toBeTruthy()
    expect(screen.getByText('Баны недоступны')).toBeTruthy()
  })

  it('reports a failed session refresh after revoke instead of swallowing it', async () => {
    api.getActiveWebSessions
      .mockResolvedValueOnce([activeSession, { ...activeSession, session_id: 'sess-2', is_current: false }] as never)
      .mockRejectedValueOnce(new api.ApiError('Сессии недоступны'))
    api.revokeActiveWebSession.mockResolvedValueOnce({ message: 'Сессия отозвана' })
    render(<SecurityTab part="activity" />)

    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать' }))

    expect(api.revokeActiveWebSession).toHaveBeenCalledWith('sess-2')
    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Сессии недоступны'))
    expect(await screen.findByText('Не удалось загрузить активные сессии')).toBeTruthy()
  })
})

describe('SecurityTab scanner bans', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('counts the remaining ban time down without reloading the list', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    api.getScannerBans.mockResolvedValue({
      active_bans: [{ ip: '198.51.100.7', ban_until: 0, remaining_seconds: 900, strikes: 3, long_term: false }],
    })
    render(<SecurityTab part="activity" />)
    expect(await screen.findByText('15 мин')).toBeTruthy()

    await act(async () => {
      vi.advanceTimersByTime(10 * 60 * 1000)
    })

    expect(screen.getByText('5 мин')).toBeTruthy()
  })
})
