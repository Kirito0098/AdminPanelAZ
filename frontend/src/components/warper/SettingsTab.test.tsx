// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getWarperMode: vi.fn<() => Promise<{ mode: Record<string, unknown> }>>(async () => ({
    mode: { outbound_mode: 'warp', mtu: 1420, log_level: 'info' },
  })),
  getWarperSettingsOptions: vi.fn(async () => ({ warp_keys: [], wg_configs: [], ovpn_configs: [] })),
  getWarperSingboxStatus: vi.fn(async () => ({})),
  getWarperSubnets: vi.fn(async () => ({ subnets: {} })),
  setWarperModeSlave: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeWg: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeVless: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeHy2: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeOpenVpn: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeWarp: vi.fn(async () => ({ message: 'ok' })),
  setWarperModeSlaveLink: vi.fn(async () => ({ message: 'ok' })),
  setWarperMtu: vi.fn(async () => ({ message: 'ok' })),
  setWarperSubnet: vi.fn(async () => ({ message: 'ok' })),
  setWarperLogLevel: vi.fn(async () => ({ message: 'ok' })),
  setWarperFullVpn: vi.fn(async () => ({ message: 'ok' })),
  setWarperAutopatch: vi.fn(async () => ({ message: 'ok' })),
  postWarperSingbox: vi.fn(async () => ({ message: 'ok' })),
  postWarperResync: vi.fn(async () => ({ message: 'ok' })),
  postWarperRestartKresd: vi.fn(async () => ({ message: 'ok' })),
  forgetWarperOvpnCredentials: vi.fn(async () => ({ message: 'ok' })),
  checkWarperUpdates: vi.fn(async () => ({ update_available: false, current_version: '1', latest_version: '1' })),
}))

const node = vi.hoisted(() => ({
  active: { id: 1, name: 'node-a' } as { id: number; name: string },
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: node.active }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

import SettingsTab, { resolveWarpKeySource } from '@/components/warper/SettingsTab'

const HEALTH = { installed: true } as never

async function selectSlaveMode() {
  fireEvent.click(await screen.findByText('Slave'))
  const link = await screen.findByLabelText('Ссылка донора')
  return link as HTMLInputElement
}

beforeEach(() => {
  node.active = { id: 1, name: 'node-a' }
  for (const fn of Object.values(api)) fn.mockClear()
})

afterEach(() => {
  cleanup()
})

describe('SettingsTab черновики при смене узла', () => {
  it('не отправляет ссылку донора прежнего узла на новый', async () => {
    const { rerender } = render(<SettingsTab health={HEALTH} />)
    const link = await selectSlaveMode()
    fireEvent.change(link, { target: { value: 'ss://old-node-donor' } })
    expect(link.value).toBe('ss://old-node-donor')

    node.active = { id: 2, name: 'node-b' }
    rerender(<SettingsTab health={HEALTH} />)

    await waitFor(() => expect(screen.queryByLabelText('Ссылка донора')).toBeNull())
    const fresh = await selectSlaveMode()
    expect(fresh.value).toBe('')
    const apply = screen.getByRole('button', { name: 'Применить Slave' }) as HTMLButtonElement
    expect(apply.disabled).toBe(true)
  })

  it('не переносит пароль OpenVPN между узлами', async () => {
    const { rerender } = render(<SettingsTab health={HEALTH} />)
    fireEvent.click(await screen.findByText('OpenVPN'))
    const password = (await screen.findByLabelText('Пароль')) as HTMLInputElement
    fireEvent.change(password, { target: { value: 'secret-of-node-a' } })

    node.active = { id: 2, name: 'node-b' }
    rerender(<SettingsTab health={HEALTH} />)

    await waitFor(() => expect(screen.queryByLabelText('Пароль')).toBeNull())
    fireEvent.click(await screen.findByText('OpenVPN'))
    const fresh = (await screen.findByLabelText('Пароль')) as HTMLInputElement
    expect(fresh.value).toBe('')
  })

  it('нормализует схему ссылки до нижнего регистра перед отправкой', async () => {
    render(<SettingsTab health={HEALTH} />)
    const link = await selectSlaveMode()
    fireEvent.change(link, { target: { value: 'SS://AbC@host.example:8388' } })
    fireEvent.click(screen.getByRole('button', { name: 'Применить Slave' }))

    await waitFor(() =>
      expect(api.setWarperModeSlaveLink).toHaveBeenCalledWith('ss://AbC@host.example:8388'),
    )
  })

  it('на HA-реплике блокирует проверку и установку обновлений AZ-WARP', async () => {
    render(<SettingsTab health={HEALTH} readonly />)

    const check = (await screen.findByRole('button', { name: /Проверить/ })) as HTMLButtonElement
    expect(check.disabled).toBe(true)
    expect(api.checkWarperUpdates).not.toHaveBeenCalled()
  })
})

describe('SettingsTab действия рядом с несохранённым', () => {
  it('действие и перечитывание не сбрасывают набранный MTU', async () => {
    render(<SettingsTab health={HEALTH} />)
    fireEvent.change(await screen.findByLabelText('MTU'), { target: { value: '1300' } })

    fireEvent.click(screen.getAllByRole('button', { name: 'Обновить' })[0])

    expect(screen.getByLabelText('MTU')).toBeTruthy()
    await waitFor(() => expect(api.getWarperMode).toHaveBeenCalledTimes(2))
    await waitFor(() => expect((screen.getByLabelText('MTU') as HTMLInputElement).value).toBe('1300'))
  })
})

describe('SettingsTab серверные поля при смене узла', () => {
  it('после ошибки загрузки нового узла очищает поля и блокирует сохранение', async () => {
    api.getWarperMode.mockResolvedValueOnce({
      mode: { outbound_mode: 'warp', mtu: 1300, log_level: 'debug', subnet: '10.1.0.0/16', fullvpn: true },
    })
    const { rerender } = render(<SettingsTab health={HEALTH} />)
    expect(((await screen.findByLabelText('MTU')) as HTMLInputElement).value).toBe('1300')
    expect((screen.getByLabelText('Fake-подсеть') as HTMLInputElement).value).toBe('10.1.0.0/16')
    expect(screen.getByRole('switch', { name: 'FullVPN: включён' })).toBeTruthy()

    api.getWarperMode.mockRejectedValueOnce(new Error('Агент узла не ответил'))
    node.active = { id: 2, name: 'node-b' }
    rerender(<SettingsTab health={HEALTH} />)

    expect(await screen.findByText('Не удалось загрузить настройки AZ-WARP')).toBeTruthy()
    expect((screen.getByLabelText('MTU') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('Fake-подсеть') as HTMLInputElement).value).toBe('')
    expect(screen.getByRole('switch', { name: 'FullVPN: выключен' })).toBeTruthy()
    const saveButtons = screen.getAllByRole('button', { name: 'Сохранить' }) as HTMLButtonElement[]
    expect(saveButtons.every((btn) => btn.disabled)).toBe(true)
  })

  it('не оставляет значения узла A при частичном ответе узла B', async () => {
    api.getWarperMode.mockResolvedValueOnce({
      mode: { outbound_mode: 'warp', mtu: 1300, log_level: 'debug', subnet: '10.1.0.0/16', fullvpn: true },
    })
    const { rerender } = render(<SettingsTab health={HEALTH} />)
    expect(((await screen.findByLabelText('MTU')) as HTMLInputElement).value).toBe('1300')
    expect((screen.getByLabelText('Fake-подсеть') as HTMLInputElement).value).toBe('10.1.0.0/16')

    api.getWarperMode.mockResolvedValueOnce({ mode: { outbound_mode: 'warp' } })
    node.active = { id: 2, name: 'node-b' }
    rerender(<SettingsTab health={HEALTH} />)

    await waitFor(() =>
      expect((screen.getByLabelText('MTU') as HTMLInputElement).value).toBe(''),
    )
    expect((screen.getByLabelText('Fake-подсеть') as HTMLInputElement).value).toBe('')
    expect(screen.getByRole('switch', { name: 'FullVPN: выключен' })).toBeTruthy()
    const saveButtons = screen.getAllByRole('button', { name: 'Сохранить' }) as HTMLButtonElement[]
    expect(saveButtons.every((btn) => btn.disabled)).toBe(true)
  })
})

describe('resolveWarpKeySource', () => {
  it('классифицирует пути ключей и пустое значение', () => {
    expect(resolveWarpKeySource('/etc/wireguard/warp.conf')).toBe('system')
    expect(resolveWarpKeySource('/root/warper/wgcf/wgcf-profile.conf')).toBe('wgcf')
    expect(resolveWarpKeySource('/root/wgcf-profile.conf')).toBe('root')
    expect(resolveWarpKeySource('local')).toBe('auto')
    expect(resolveWarpKeySource('')).toBeNull()
    expect(resolveWarpKeySource(undefined)).toBeNull()
  })
})
