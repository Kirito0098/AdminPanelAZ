// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConfigTag, VpnConfig } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  bulkConfigOp: vi.fn(),
  createConfigTag: vi.fn(),
  deleteConfig: vi.fn(),
  deleteConfigTag: vi.fn(),
  getConfigTags: vi.fn(),
  getOpenVpnGroup: vi.fn(),
  setOpenVpnGroup: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/components/dashboard/ConfigCard', async () => {
  const React = await import('react')
  return {
    default: (props: Record<string, unknown>) => {
      const config = props.config as VpnConfig
      return React.createElement(
        'div',
        { 'data-testid': `card-${config.id}` },
        React.createElement('span', null, config.client_name),
        props.showSelect
          ? React.createElement(
              'button',
              {
                type: 'button',
                'aria-label': `select-${config.id}`,
                'aria-pressed': props.selected,
                onClick: () =>
                  (props.onSelectChange as ((checked: boolean) => void) | undefined)?.(
                    !props.selected,
                  ),
              },
              props.selected ? 'selected' : 'unselected',
            )
          : null,
      )
    },
  }
})
vi.mock('@/components/dashboard/ConfigCardViewSettings', () => ({ default: () => null }))
vi.mock('@/components/dashboard/ClientActionsDialog', () => ({ default: () => null }))
vi.mock('@/components/dashboard/ConfigOwnerSelect', () => ({ default: () => null }))
vi.mock('@/components/shared/ConfirmDialog', () => ({
  default: ({ open, onConfirm }: { open: boolean; onConfirm: () => void }) =>
    open ? <button data-testid="confirm" onClick={onConfirm} /> : null,
  ConfirmDialogHost: () => null,
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

import ConfigCardsSection from '@/components/dashboard/ConfigCardsSection'

const VIP: ConfigTag = { id: 1, name: 'vip' }
const OFFICE: ConfigTag = { id: 2, name: 'office' }

function config(id: number, tags: ConfigTag[]): VpnConfig {
  return {
    id,
    client_name: `client-${id}`,
    vpn_type: 'openvpn',
    owner_id: 1,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    profile_files: [],
    tags,
  } as VpnConfig
}

async function filterByTag(tag: ConfigTag) {
  const toggle = screen.getAllByRole('button', { expanded: false })
    .find((button) => button.getAttribute('aria-controls') === 'client-filters')
  if (!toggle) throw new Error('Missing client filter toggle')
  fireEvent.click(toggle)
  fireEvent.click(await screen.findByRole('button', { name: tag.name, pressed: false }))
}

function baseProps() {
  return {
    policies: {},
    visibilityPolicy: null,
    userRole: 'admin' as const,
    currentUserId: 1,
    canManageConfigs: true,
    ownerCandidates: [],
    connectionMap: null,
    filesLoading: false,
    trafficPeriod: '30' as const,
    onTrafficPeriodChange: vi.fn(),
    onRefresh: vi.fn(async () => {}),
    onDownload: vi.fn(async () => {}),
    onNotifySuccess: vi.fn(),
    onNotifyWarning: vi.fn(),
    onNotifyError: vi.fn(),
  }
}

beforeEach(() => {
  api.getConfigTags.mockReset()
  api.getOpenVpnGroup.mockReset()
  api.getOpenVpnGroup.mockResolvedValue({ group: 'GROUP_UDP\\TCP', options: [] })
})

afterEach(() => {
  cleanup()
})

describe('ConfigCardsSection теги', () => {
  it('сбрасывает фильтр тегов и выбор при смене активного узла и перезапрашивает теги', async () => {
    api.getConfigTags.mockResolvedValueOnce([VIP]).mockResolvedValueOnce([VIP])
    const props = baseProps()
    const view = render(
      <ConfigCardsSection {...props} configs={[config(1, [VIP])]} activeNodeId={1} />,
    )

    await screen.findByTestId('card-1')
    await filterByTag(VIP)
    fireEvent.click(screen.getByRole('button', { name: 'select-1' }))
    expect(screen.getByRole('button', { name: 'select-1', pressed: true })).toBeTruthy()

    view.rerender(
      <ConfigCardsSection {...props} configs={[config(1, [])]} activeNodeId={2} />,
    )

    await waitFor(() => expect(api.getConfigTags).toHaveBeenCalledTimes(2))
    expect(await screen.findByRole('button', { name: 'select-1', pressed: false })).toBeTruthy()
    expect(api.getOpenVpnGroup).toHaveBeenCalledTimes(2)
  })

  it('кнопка сброса очищает и фильтр тегов', async () => {
    api.getConfigTags.mockResolvedValue([VIP, OFFICE])
    render(
      <ConfigCardsSection
        {...baseProps()}
        configs={[config(1, [VIP]), config(2, [OFFICE])]}
        activeNodeId={1}
      />,
    )

    expect(await screen.findByTestId('card-2')).toBeTruthy()
    await filterByTag(VIP)
    expect(screen.queryByTestId('card-2')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Сбросить фильтры' }))

    expect(await screen.findByTestId('card-2')).toBeTruthy()
  })

  it('сообщает об ошибке загрузки тегов вместо молчаливого пустого списка', async () => {
    api.getConfigTags.mockRejectedValueOnce(new api.ApiError('Теги недоступны'))
    const onNotifyError = vi.fn()
    render(
      <ConfigCardsSection
        {...baseProps()}
        onNotifyError={onNotifyError}
        configs={[config(1, [])]}
        activeNodeId={1}
      />,
    )

    await waitFor(() => expect(onNotifyError).toHaveBeenCalledWith('Теги недоступны'))
  })
})

it('при смешанном выборе отправляет продление сертификатов только для OpenVPN', async () => {
  api.getConfigTags.mockResolvedValue([])
  api.bulkConfigOp.mockResolvedValueOnce({ task_id: 'renew' })
  const { container } = render(
    <ConfigCardsSection
      {...baseProps()}
      configs={[config(1, []), { ...config(2, []), vpn_type: 'wireguard' }]}
      activeNodeId={1}
    />,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'select-2' }))
  expect(container.querySelector('[data-bulk="renew_cert"]')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'select-1' }))
  fireEvent.click(container.querySelector('[data-bulk="renew_cert"]')!)
  fireEvent.click(screen.getByTestId('confirm'))
  await waitFor(() => expect(api.bulkConfigOp).toHaveBeenCalledWith(
    expect.objectContaining({ operation: 'renew_cert', config_ids: [1] }),
  ))
})
