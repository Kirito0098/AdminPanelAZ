// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { UserProvisioningCard } from '@/types'

const usersApi = vi.hoisted(() => ({
  extendUserAccess: vi.fn(),
  resumeUser: vi.fn(),
  suspendUser: vi.fn(),
  addProvisioningConfig: vi.fn(),
  removeProvisioningConfig: vi.fn(),
  updateProvisioning: vi.fn(),
})) 
const nodesApi = vi.hoisted(() => ({ getNodes: vi.fn(), getNodeSyncGroups: vi.fn() }))
const messagesApi = vi.hoisted(() => ({ getUserUnreadCount: vi.fn(async () => ({ count: 0 })) }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/users', () => usersApi)
vi.mock('@/api/nodes', () => nodesApi)
vi.mock('@/api/messages', () => messagesApi)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: (key: string) => key === 'user_provisioning' }),
}))

import UserCard from '@/components/users/UserCard'

function card(): UserProvisioningCard {
  return {
    user: {
      id: 7,
      username: 'ivan',
      role: 'user',
      must_change_password: false,
      created_at: '2026-01-01T00:00:00',
      client_base_name: 'ivan',
      plan_config_indexes: [1],
      plan_protocols: ['openvpn'],
      plan_config_count: 1,
      plan_node_ids: [1],
      node_ids: [1],
      provision_state: 'ok',
    },
    has_plan: true,
    desired: {
      client_base_name: 'ivan',
      node_ids: [1],
      desired_protocols: ['openvpn'],
      plan_config_indexes: [1],
    },
    suggested: null,
    plan: { create: [], delete: [], conflict: [], skipped: [], blocked: false, block_reason: null },
    configs: [],
    last_task: null,
    grace_hold: null,
  } as unknown as UserProvisioningCard
}

function renderCard() {
  return render(
    <MemoryRouter>
      <UserCard card={card()} onSave={vi.fn()} onDelete={vi.fn()} onRefresh={vi.fn()} />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  nodesApi.getNodes.mockResolvedValue([
    {
      id: 1,
      name: 'node-a',
      node_kind: 'vpn',
      status: 'online',
      metadata: {},
      is_local: true,
      mtls_enabled: false,
      host: 'a',
      port: 9100,
      created_at: '',
      updated_at: '',
    },
  ])
  nodesApi.getNodeSyncGroups.mockResolvedValue([])
})

afterEach(() => {
  cleanup()
})

describe('UserCard вкладка плана', () => {
  it('вкладка «Конфиги» остаётся смонтированной на другой вкладке', async () => {
    renderCard()

    fireEvent.click(screen.getByRole('tab', { name: 'Конфиги' }))
    fireEvent.click(await screen.findByRole('tab', { name: 'План', hidden: true }))
    await waitFor(() => expect(nodesApi.getNodes).toHaveBeenCalled())
    const baseName = (await screen.findByLabelText('Базовое имя конфигов')) as HTMLInputElement
    expect(baseName.value).toBe('ivan')

    fireEvent.change(baseName, { target: { value: 'ivan-new' } })
    await waitFor(() => expect(screen.getByTitle(/есть несохранённые изменения/i)).toBeTruthy())

    fireEvent.click(screen.getByRole('tab', { name: 'Трафик' }))
    fireEvent.click(screen.getByRole('tab', { name: 'Конфиги' }))

    const again = (await screen.findByLabelText('Базовое имя конфигов')) as HTMLInputElement
    expect(again.value).toBe('ivan-new')
  })
})
