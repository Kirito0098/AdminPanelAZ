// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UserConfigsSection from './UserConfigsSection'
import type { UserProvisioningCard } from '@/types'

const api = vi.hoisted(() => ({
  deleteUserConfig: vi.fn(),
  downloadUserConfigFile: vi.fn(),
  getUserConfigFiles: vi.fn(),
  setUserConfigAccessOp: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/users', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

vi.mock('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({
    children,
    onClick,
  }: {
    children: React.ReactNode
    onClick?: () => void
  }) => (
    <button type="button" onClick={onClick}>
      {children}
    </button>
  ),
  DropdownMenuSeparator: () => null,
}))

function card(): UserProvisioningCard {
  return {
    user: {
      id: 1,
      username: 'someone',
      role: 'user',
      client_base_name: 'someone',
      plan_config_indexes: [],
      desired_protocols: [],
      panel_login_enabled: false,
      provision_state: 'active',
      access_until: null,
      node_ids: [3],
      config_quota: null,
    },
    has_plan: false,
    desired: {},
    suggested: null,
    plan: {},
    configs: [
      {
        name: 'someone',
        nodes: [
          { node_id: 3, node_label: 'fi-1', vpn_type: 'openvpn', config_id: 7 },
        ],
      },
    ],
    last_task: null,
    grace_hold: null,
  } as unknown as UserProvisioningCard
}

beforeEach(() => {
  api.deleteUserConfig.mockReset()
  api.setUserConfigAccessOp.mockReset()
  api.deleteUserConfig.mockResolvedValue({ success: true })
  api.setUserConfigAccessOp.mockResolvedValue({ success: true })
  notif.success.mockReset()
  notif.error.mockReset()
})

afterEach(cleanup)

describe('UserConfigsSection после мутаций', () => {
  it('перечитывает карточку после удаления конфига', async () => {
    const onRefresh = vi.fn()
    render(<UserConfigsSection userId={1} card={card()} onRefresh={onRefresh} />)

    fireEvent.click(screen.getByRole('button', { name: 'Удалить конфиг' }))
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(api.deleteUserConfig).toHaveBeenCalledWith(1, 7))
    expect(onRefresh).toHaveBeenCalledTimes(1)
  })

  it('блокировка конфига из карточки шлёт block_perm и обновляет карточку', async () => {
    const onRefresh = vi.fn()
    render(<UserConfigsSection userId={1} card={card()} onRefresh={onRefresh} />)

    fireEvent.click(screen.getByRole('button', { name: 'Доступ к конфигу' }))
    fireEvent.click(screen.getByRole('button', { name: 'Заблокировать без срока' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать' }))

    await waitFor(() =>
      expect(api.setUserConfigAccessOp).toHaveBeenCalledWith(1, 7, {
        op: 'block_perm',
        days: undefined,
      }),
    )
    expect(notif.success).toHaveBeenCalledTimes(1)
    expect(notif.error).not.toHaveBeenCalled()
    expect(onRefresh).toHaveBeenCalledTimes(1)
  })

  it('сбой узла не выдаётся за отсутствие файлов', async () => {
    api.getUserConfigFiles.mockRejectedValue(new Error('Узел не ответил'))
    render(<UserConfigsSection userId={1} card={card()} />)

    fireEvent.click(screen.getByTitle('Скачать'))

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    expect(notif.error).toHaveBeenCalledTimes(1)
  })
})
