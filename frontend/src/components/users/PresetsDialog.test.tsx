// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import PresetsDialog from './PresetsDialog'

const usersApi = vi.hoisted(() => ({
  listPresets: vi.fn<() => Promise<unknown>>(),
  createPreset: vi.fn(),
  updatePreset: vi.fn(),
  deletePreset: vi.fn(),
}))

const nodesApi = vi.hoisted(() => ({
  getNodes: vi.fn(async () => []),
  getNodeSyncGroups: vi.fn(async () => []),
}))

vi.mock('@/api/users', () => usersApi)
vi.mock('@/api/nodes', () => nodesApi)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('PresetsDialog: загрузка шаблонов', () => {
  it('ошибка загрузки не выдаётся за «Ни одного шаблона»', async () => {
    usersApi.listPresets.mockRejectedValueOnce(new Error('Раздел «Предоставление доступа» отключён администратором'))

    render(<PresetsDialog open onOpenChange={() => {}} />)

    expect(
      await screen.findByText('Раздел «Предоставление доступа» отключён администратором'),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Ни одного шаблона')).toBeNull()
  })

  it('пустой успешный ответ по-прежнему показывает «Ни одного шаблона»', async () => {
    usersApi.listPresets.mockResolvedValueOnce([])

    render(<PresetsDialog open onOpenChange={() => {}} />)

    expect(await screen.findByText('Ни одного шаблона')).toBeTruthy()
  })

  it('«Повторить» перезапрашивает список', async () => {
    usersApi.listPresets
      .mockRejectedValueOnce(new Error('Панель перезапускается'))
      .mockResolvedValueOnce([])

    render(<PresetsDialog open onOpenChange={() => {}} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('Ни одного шаблона')).toBeTruthy()
    expect(usersApi.listPresets).toHaveBeenCalledTimes(2)
  })
})

describe('PresetsDialog: узлы и квота', () => {
  it('квота 0 отображается как без лимита', async () => {
    usersApi.listPresets.mockResolvedValueOnce([
      {
        id: 1,
        name: 'Базовый',
        node_ids: [],
        protocols: ['openvpn'],
        config_count: 1,
        config_quota: 0,
        traffic_limit_bytes: null,
        access_days: 30,
        is_default: false,
      },
    ])

    render(<PresetsDialog open onOpenChange={() => {}} />)

    expect(await screen.findByText(/без лимита/)).toBeTruthy()
    expect(screen.queryByText(/квота 0/)).toBeNull()
  })

  it('ошибка загрузки узлов показывает текст и повтор вместо «Нет доступных узлов»', async () => {
    usersApi.listPresets.mockResolvedValueOnce([])
    nodesApi.getNodes.mockRejectedValueOnce(new Error('Узлы недоступны'))

    render(<PresetsDialog open onOpenChange={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: /Создать шаблон/ }))

    expect(await screen.findByText(/Узлы недоступны/)).toBeTruthy()
    expect(screen.queryByText('Нет доступных узлов.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
  })
})
