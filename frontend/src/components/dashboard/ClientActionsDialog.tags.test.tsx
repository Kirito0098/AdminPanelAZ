// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConfigTag, VpnConfig } from '@/types'

const api = vi.hoisted(() => ({
  setConfigTags: vi.fn(),
  updateConfig: vi.fn(),
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: { id: 1, name: 'node-a' } }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

import ClientActionsDialog from '@/components/dashboard/ClientActionsDialog'

const VIP: ConfigTag = { id: 1, name: 'vip', color: null } as ConfigTag
const OFFICE: ConfigTag = { id: 2, name: 'office', color: null } as ConfigTag

function config(tags: ConfigTag[]): VpnConfig {
  return {
    id: 42,
    client_name: 'ivan',
    vpn_type: 'openvpn',
    owner_id: 1,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
    tags,
  } as unknown as VpnConfig
}

function renderDialog(current: VpnConfig, onRefresh = vi.fn(async () => {}), profileFirst = true) {
  return render(
    <ClientActionsDialog
      profileFirst={profileFirst}
      config={current}
      tab="openvpn"
      userRole="admin"
      currentUserId={1}
      canManageConfigs
      ownerCandidates={[]}
      allTags={[VIP, OFFICE]}
      open
      onOpenChange={vi.fn()}
      onRefresh={onRefresh}
      onDownload={vi.fn(async () => {})}
      onNotifySuccess={vi.fn()}
      onNotifyError={vi.fn()}
    />,
  )
}

beforeEach(() => {
  api.setConfigTags.mockReset()
  api.updateConfig.mockReset()
})

afterEach(() => {
  cleanup()
})

describe('ClientActionsDialog теги', () => {
  it('следующий клик по тегу строится на сохранённом наборе, а не на снимке', async () => {
    api.setConfigTags.mockResolvedValueOnce([VIP])
    const onRefresh = vi.fn(async () => {})
    const { rerender } = renderDialog(config([]), onRefresh)

    fireEvent.click(await screen.findByRole('button', { name: 'vip' }))
    await waitFor(() => expect(api.setConfigTags).toHaveBeenCalledWith(42, [1]))
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'office' }) as HTMLButtonElement).disabled).toBe(false),
    )

    // Родитель ещё не перечитал список: диалог получает тот же снимок конфига.
    api.setConfigTags.mockResolvedValueOnce([VIP, OFFICE])
    rerender(
      <ClientActionsDialog
        profileFirst
        config={config([])}
        tab="openvpn"
        userRole="admin"
        currentUserId={1}
        canManageConfigs
        ownerCandidates={[]}
        allTags={[VIP, OFFICE]}
        open
        onOpenChange={vi.fn()}
        onRefresh={onRefresh}
        onDownload={vi.fn(async () => {})}
        onNotifySuccess={vi.fn()}
        onNotifyError={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'office' }))

    await waitFor(() => expect(api.setConfigTags).toHaveBeenCalledTimes(2))
    expect(api.setConfigTags.mock.calls).toEqual([
      [42, [1]],
      [42, [1, 2]],
    ])
  })
})

it('сохраняет изменение устройства после перехода из действий, не перезаписывая описание и ОС', async () => {
  const onRefresh = vi.fn(async () => {})
  renderDialog({ ...config([]), description: 'Existing', device: 'phone', os: 'Android' }, onRefresh, false)
  const actions = screen.getByRole('tabpanel')
  expect(actions.querySelector('[data-key="traffic-limit"]')).toBeTruthy()
  const profile = screen.getByRole('tab', { name: 'Профиль' })
  fireEvent.mouseDown(profile, { button: 0 })
  const device = await screen.findByRole('combobox', { name: 'Устройство' })
  fireEvent.change(device, { target: { value: '' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await waitFor(() => expect(api.updateConfig).toHaveBeenCalledWith(42, { device: '' }))
  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1))
})
