// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SecurityTab from './SecurityTab'
import { allowlistSaveError, parseAllowlistInput } from './ipAllowlistUi'
import type { SecuritySettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getSecuritySettings: vi.fn(),
  updateSecuritySettings: vi.fn(),
  getScannerBans: vi.fn(async () => ({ active_bans: [] })),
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

const EMPTY_LIST_TEXT = /ограничение не действует/i

beforeEach(() => {
  api.getSecuritySettings.mockResolvedValue({ ...baseSettings })
  api.updateSecuritySettings.mockResolvedValue({ ...baseSettings })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('SecurityTab IP allowlist', () => {
  it('blocks saving when an entry is not an IP or subnet', async () => {
    api.getSecuritySettings.mockResolvedValue({
      ...baseSettings,
      ip_restriction_enabled: true,
      allowed_ips: ['10.0.0.0/8'],
    })
    render(<SecurityTab />)

    const input = await screen.findByLabelText('Разрешённые адреса')
    fireEvent.change(input, { target: { value: '10.0.0.0/8, мусор' } })
    expect(await screen.findByText(/Некорректные адреса: мусор/)).toBeTruthy()

    const saveButton = screen.getAllByRole('button', { name: 'Сохранить' })[0]
    expect((saveButton as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(saveButton)

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
  })

  it('does not enable the restriction with an empty list', async () => {
    render(<SecurityTab />)

    const toggle = await screen.findByLabelText('Разрешать вход только с указанных IP-адресов')
    fireEvent.click(toggle)

    expect(api.updateSecuritySettings).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalledWith(expect.stringMatching(EMPTY_LIST_TEXT))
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

describe('parseAllowlistInput', () => {
  it('separates valid addresses and subnets from typos', () => {
    expect(parseAllowlistInput('10.0.0.0/8, 192.168.1.5,::1, мусор, 10.0.0.0/33')).toEqual({
      entries: ['10.0.0.0/8', '192.168.1.5', '::1'],
      invalid: ['мусор', '10.0.0.0/33'],
    })
  })

  it('accepts an empty list only while the restriction is off', () => {
    const empty = parseAllowlistInput('')
    expect(allowlistSaveError(empty, false)).toBeNull()
    expect(allowlistSaveError(empty, true)).toMatch(EMPTY_LIST_TEXT)
  })
})
