// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
const featureState = vi.hoisted(() => ({ disabled: new Set<string>() }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: (key: string) => !featureState.disabled.has(key) }),
}))

import UserAccessSection from '@/components/users/UserAccessSection'
import { protocolLabel } from '@/lib/vpnTypes'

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
  featureState.disabled.clear()
  nodesApi.getNodes.mockReset()
  nodesApi.getNodeSyncGroups.mockReset()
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
  it('считает только выданные пары узла и протокола из плана', async () => {
    nodesApi.getNodeSyncGroups.mockResolvedValue([])
    const profile = { node_id: 1, node_label: 'node-a', vpn_type: 'openvpn' as const, config_id: 7 }
    render(<UserAccessSection card={card({ desired_protocols: ['openvpn', 'wireguard'] }, {
      configs: [{ name: 'ivan', nodes: [
        profile,
        { ...profile, node_id: 2, config_id: null },
        { ...profile, node_id: 3, config_id: 8 },
        { ...profile, vpn_type: 'amneziawg2', config_id: 9 },
      ] }],
    })} />)
    expect(await screen.findByText(/1\/4$/)).toBeTruthy()
  })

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

describe('UserAccessSection протоколы и ошибки загрузки', () => {
  it('показывает только включённые тумблерами протоколы', async () => {
    featureState.disabled.add('openvpn')
    render(<UserAccessSection card={card()} />)
    await waitFor(() => expect(nodesApi.getNodeSyncGroups).toHaveBeenCalled())

    expect(screen.queryByLabelText(protocolLabel('openvpn'))).toBeNull()
    expect(screen.getByLabelText(protocolLabel('wireguard'))).toBeTruthy()
    expect(screen.getByLabelText(protocolLabel('amneziawg2'))).toBeTruthy()
  })

  it('ошибка загрузки узлов не выдаётся за «В панели нет узлов» и имеет повтор', async () => {
    nodesApi.getNodes.mockRejectedValueOnce(new Error('Узлы недоступны'))

    render(<UserAccessSection card={card()} />)

    expect(await screen.findByText(/Узлы недоступны/)).toBeTruthy()
    expect(screen.queryByText('В панели нет узлов')).toBeNull()
    const retry = screen.getByRole('button', { name: 'Повторить' })
    fireEvent.click(retry)
    expect(await screen.findByText('node-a')).toBeTruthy()
  })

  it('ошибка загрузки HA-групп показывается предупреждением с повтором', async () => {
    nodesApi.getNodeSyncGroups.mockRejectedValueOnce(new Error('HA недоступны'))

    render(<UserAccessSection card={card()} />)

    expect(await screen.findByText(/Не удалось получить HA-группы/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
  })
})
