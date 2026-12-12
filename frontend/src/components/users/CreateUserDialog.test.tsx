// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/api/configs', () => ({
  getAssignableConfigs: vi.fn(async () => [
    {
      id: 42,
      client_name: 'ivan-phone',
      vpn_type: 'openvpn',
      node_name: 'node-1',
      description: null,
      owner_id: 1,
      owner_username: 'admin',
      owner_is_admin: true,
    },
  ]),
}))

vi.mock('@/api/nodes', () => ({
  getNodes: vi.fn(async () => []),
  getNodeSyncGroups: vi.fn(async () => []),
}))

vi.mock('@/api/users', () => ({
  listPresets: vi.fn(async () => []),
}))

const { featureModules } = vi.hoisted(() => {
  const isEnabled = (key: string) => key === 'user_provisioning' || key === 'openvpn'
  return {
    featureModules: {
      features: {},
      frontendPaths: {},
      settingsTabs: {},
      loading: false,
      isEnabled,
      isPathEnabled: () => true,
      isSettingsTabEnabled: () => true,
      refresh: async () => {},
    },
  }
})

vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => featureModules,
}))

const { default: CreateUserDialog } = await import('./CreateUserDialog')
const { setActiveTimeZone } = await import('@/lib/datetime')

const originalTz = process.env.TZ

beforeEach(() => {
  process.env.TZ = 'Asia/Tokyo'
  setActiveTimeZone('Europe/Moscow')
})

afterEach(() => {
  cleanup()
  setActiveTimeZone(null)
  process.env.TZ = originalTz
})

afterAll(() => {
  process.env.TZ = originalTz
})

describe('CreateUserDialog access date', () => {
  it('sends the chosen day as its panel-timezone end of day', async () => {
    const onCreate = vi.fn()
    render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={onCreate} />)

    fireEvent.click(screen.getByLabelText('Без новых конфигов (привязать существующие)'))
    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))

    const configCheckbox = await screen.findByRole('checkbox')
    fireEvent.click(configCheckbox)
    fireEvent.change(screen.getByLabelText('Срок доступа (необязательно)'), {
      target: { value: '2026-12-31' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))

    fireEvent.click(await screen.findByRole('button', { name: /Создать абонента/ }))

    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith(
        expect.objectContaining({
          mode: 'from_existing',
          username: 'ivan',
          access_until: '2026-12-31T20:59:59.999Z',
        }),
      ),
    )
  })
})
