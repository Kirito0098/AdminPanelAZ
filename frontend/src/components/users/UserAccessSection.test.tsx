// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { UserProvisioningCard } from '@/types'

const nodesApi = vi.hoisted(() => ({ getNodes: vi.fn(), getNodeSyncGroups: vi.fn() }))
const usersApi = vi.hoisted(() => ({
  addProvisioningConfig: vi.fn(),
  removeProvisioningConfig: vi.fn(),
  updateProvisioning: vi.fn(),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/nodes', () => nodesApi)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))

import UserAccessSection from '@/components/users/UserAccessSection'

function card(overrides: Partial<UserProvisioningCard['desired']> = {}, cardOverrides: Partial<UserProvisioningCard> = {}): UserProvisioningCard {
  return {
    user: {
      id: 7,
      username: 'ivan',
      role: 'user',
      must_change_password: false,
      created_at: '2026-01-01T00:00:00',
      ...overrides,
    },
    has_plan: true,
    desired: {
      client_base_name: 'ivan',
      node_ids: [1, 2],
      desired_protocols: ['openvpn'],
      plan_config_indexes: [1],
      ...overrides,
    },
    suggested: null,
    plan: { create: [], delete: [], conflict: [], skipped: [], blocked: false, block_reason: null },
    configs: [],
    last_task: null,
    grace_hold: null,
    ...cardOverrides,
  } as unknown as UserProvisioningCard
}

beforeEach(() => {
  nodesApi.getNodes.mockResolvedValue([
    { id: 1, name: 'node-a', node_kind: 'vpn', status: 'online', metadata: {}, is_local: true, mtls_enabled: false, host: 'a', port: 9100, created_at: '', updated_at: '' },
    { id: 2, name: 'node-b', node_kind: 'vpn', status: 'online', metadata: {}, is_local: false, mtls_enabled: false, host: 'b', port: 9100, created_at: '', updated_at: '' },
  ])
  nodesApi.getNodeSyncGroups.mockResolvedValue([{ replica_node_ids: [2] }])
})

afterEach(() => {
  cleanup()
})

describe('UserAccessSection база сравнения плана', () => {
  it('узел-реплика не создаёт ложное «Не сохранено»', async () => {
    const onDirtyChange = vi.fn()
    render(<UserAccessSection card={card()} onDirtyChange={onDirtyChange} />)

    await waitFor(() => expect(nodesApi.getNodeSyncGroups).toHaveBeenCalled())
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(false))
    expect(screen.queryByText('Не сохранено')).toBeNull()
  })

  it('перечитанная карточка обновляет базу и чистый черновик', async () => {
    const { rerender } = render(<UserAccessSection card={card()} />)
    await waitFor(() => expect(nodesApi.getNodeSyncGroups).toHaveBeenCalled())

    const next = card(
      { client_base_name: 'petr', plan_config_indexes: [1, 2] },
      { has_plan: false },
    )
    rerender(<UserAccessSection card={next} />)

    const baseName = (await screen.findByLabelText('Базовое имя конфигов')) as HTMLInputElement
    await waitFor(() => expect(baseName.value).toBe('petr'))
    expect(screen.queryByText('Не сохранено')).toBeNull()
  })
})
