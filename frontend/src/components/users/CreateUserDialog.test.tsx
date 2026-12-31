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
      settingsTabs: {},
      loading: false,
      isEnabled,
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
const nodesApi = await import('@/api/nodes')
const configsApi = await import('@/api/configs')

const originalTz = process.env.TZ

beforeEach(() => {
  process.env.TZ = 'Asia/Tokyo'
  setActiveTimeZone('Europe/Moscow')
})

afterEach(() => {
  vi.useRealTimers()
  cleanup()
  setActiveTimeZone(null)
  process.env.TZ = originalTz
})

afterAll(() => {
  process.env.TZ = originalTz
})

describe('CreateUserDialog: загрузка узлов', () => {
  it('не тянет узлы и HA-группы, пока диалог закрыт', async () => {
    const getNodes = vi.mocked(nodesApi.getNodes)
    const getNodeSyncGroups = vi.mocked(nodesApi.getNodeSyncGroups)
    getNodes.mockClear()
    getNodeSyncGroups.mockClear()

    const view = render(<CreateUserDialog open={false} onOpenChange={vi.fn()} onCreate={vi.fn()} />)

    expect(getNodes).not.toHaveBeenCalled()
    expect(getNodeSyncGroups).not.toHaveBeenCalled()

    view.rerender(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)

    await waitFor(() => expect(getNodes).toHaveBeenCalledTimes(1))
    expect(getNodeSyncGroups).toHaveBeenCalledTimes(1)
  })

  it('после повторного открытия перечитывает узлы', async () => {
    const getNodes = vi.mocked(nodesApi.getNodes)
    getNodes.mockClear()

    const view = render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)
    await waitFor(() => expect(getNodes).toHaveBeenCalledTimes(1))

    view.rerender(<CreateUserDialog open={false} onOpenChange={vi.fn()} onCreate={vi.fn()} />)
    view.rerender(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)

    await waitFor(() => expect(getNodes).toHaveBeenCalledTimes(2))
  })

  it('не глушит ошибку HA-групп молча', async () => {
    vi.mocked(nodesApi.getNodeSyncGroups).mockRejectedValueOnce(new Error('offline'))

    render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.change(screen.getByLabelText('Базовое имя конфигов'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))

    expect(await screen.findByText(/Не удалось получить HA-группы/)).toBeTruthy()
  })
})

describe('CreateUserDialog: квота и ошибки загрузки', () => {
  it('передаёт введённый 0 как безлимит, а не как общий лимит', async () => {
    vi.mocked(nodesApi.getNodes).mockResolvedValueOnce([
      {
        id: 1,
        name: 'node-1',
        node_kind: 'vpn',
        status: 'online',
        metadata: {},
        is_local: true,
        mtls_enabled: false,
        host: 'h',
        port: 9100,
        created_at: '',
        updated_at: '',
      } as never,
    ])
    const onCreate = vi.fn()
    render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={onCreate} />)

    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.change(screen.getByLabelText('Базовое имя конфигов'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Узел node-1' }))
    fireEvent.change(screen.getByLabelText('Квота имён на абонента (необязательно)'), {
      target: { value: '0' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Создать абонента/ }))

    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith(expect.objectContaining({ config_quota: 0 })),
    )
  })

  it('ошибка загрузки узлов показывает сообщение и повтор вместо «Узлов нет»', async () => {
    vi.mocked(nodesApi.getNodes).mockRejectedValueOnce(new Error('Узлы недоступны'))
    render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.change(screen.getByLabelText('Базовое имя конфигов'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))

    expect(await screen.findByText(/Узлы недоступны/)).toBeTruthy()
    expect(screen.queryByText(/Узлов нет/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
  })

  it('ошибка загрузки конфигов показывает сообщение и повтор вместо «Нет подходящих конфигов»', async () => {
    vi.mocked(configsApi.getAssignableConfigs).mockRejectedValueOnce(new Error('Конфиги недоступны'))
    render(<CreateUserDialog open onOpenChange={vi.fn()} onCreate={vi.fn()} />)

    fireEvent.click(screen.getByLabelText('Без новых конфигов (привязать существующие)'))
    fireEvent.change(screen.getByLabelText('Логин'), { target: { value: 'ivan' } })
    fireEvent.click(screen.getByRole('button', { name: /Далее/ }))

    expect(await screen.findByText(/Конфиги недоступны/)).toBeTruthy()
    expect(screen.queryByText(/Нет подходящих конфигов/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
  })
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
    vi.setSystemTime(new Date(2026, 11, 31, 12))
    fireEvent.click(screen.getByLabelText('Срок доступа (необязательно)'))
    fireEvent.click(await screen.findByRole('button', { name: 'Сегодня' }))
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
