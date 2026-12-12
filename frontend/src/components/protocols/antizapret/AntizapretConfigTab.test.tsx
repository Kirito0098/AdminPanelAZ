// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { AntizapretSettingField, AntizapretSettingsResponse } from '@/types'

const h = vi.hoisted(() => ({
  // Активный узел, который читает замоканный useNode; setActiveNode будит подписчиков.
  nodes: {
    activeNode: { id: 1, name: 'node-a', status: 'online', is_local: true } as {
      id: number
      name: string
      status: string
      is_local: boolean
    },
    loading: false,
  },
  listeners: new Set<() => void>(),
  getAntizapretSettings: vi.fn(),
  getVpnNetworkSettings: vi.fn(),
  getNodeRemoteHosts: vi.fn(),
  updateAntizapretSettings: vi.fn(),
  applyRouting: vi.fn(),
  trackBackgroundTask: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  ApiError: class ApiError extends Error {
    status = 0
  },
  getAntizapretSettings: h.getAntizapretSettings,
  getVpnNetworkSettings: h.getVpnNetworkSettings,
  getNodeRemoteHosts: h.getNodeRemoteHosts,
  updateAntizapretSettings: h.updateAntizapretSettings,
  applyRouting: h.applyRouting,
}))

vi.mock('@/context/NodeContext', async () => {
  const React = await import('react')
  return {
    useNode: () => {
      const [, bump] = React.useReducer((n: number) => n + 1, 0)
      React.useEffect(() => {
        h.listeners.add(bump)
        return () => {
          h.listeners.delete(bump)
        }
      }, [])
      return { activeNode: h.nodes.activeNode, loading: h.nodes.loading }
    },
  }
})

vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: h.success, error: h.error, warning: h.warning }),
}))

vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: h.trackBackgroundTask, backgroundTask: null }),
}))

vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

import AntizapretConfigTab from './AntizapretConfigTab'

const MARKER_FIELD: AntizapretSettingField = {
  key: 'node_marker',
  html_id: 'node_marker',
  type: 'string',
  env: 'NODE_MARKER',
  param_label: 'NODE_MARKER',
  title: 'Метка',
  description: '',
}

function settingsFor(nodeId: number, value: string): AntizapretSettingsResponse {
  return {
    settings: { node_marker: value },
    schema: [MARKER_FIELD],
    node_id: nodeId,
    node_name: `node-${nodeId}`,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function setActiveNode(id: number, name: string) {
  act(() => {
    h.nodes = { ...h.nodes, activeNode: { ...h.nodes.activeNode, id, name } }
    h.listeners.forEach((notify) => {
      notify()
    })
  })
}

function renderTab() {
  return render(
    <MemoryRouter>
      <AntizapretConfigTab />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  h.nodes = {
    activeNode: { id: 1, name: 'node-a', status: 'online', is_local: true },
    loading: false,
  }
  h.listeners.clear()
  h.getAntizapretSettings.mockReset()
  h.getVpnNetworkSettings.mockReset().mockResolvedValue({ env_rows: [] })
  h.getNodeRemoteHosts.mockReset().mockResolvedValue({ hosts: [] })
  h.updateAntizapretSettings.mockReset()
  h.applyRouting.mockReset()
  h.trackBackgroundTask.mockReset()
  h.success.mockReset()
  h.error.mockReset()
  h.warning.mockReset()
})

afterEach(cleanup)

describe('AntizapretConfigTab: смена активного узла', () => {
  it('показывает настройки нового узла и сохраняет их, даже если ответ прежнего узла пришёл последним', async () => {
    const forNodeA = deferred<AntizapretSettingsResponse>()
    const forNodeB = deferred<AntizapretSettingsResponse>()
    h.getAntizapretSettings
      .mockReturnValueOnce(forNodeA.promise)
      .mockReturnValueOnce(forNodeB.promise)
      .mockResolvedValue(settingsFor(2, 'edited-on-b'))
    h.updateAntizapretSettings.mockResolvedValue({
      success: true,
      message: 'Сохранено',
      changes: 1,
      needs_apply: false,
      warnings: [],
      antizapret_restarted: false,
    })

    renderTab()
    await waitFor(() => expect(h.getAntizapretSettings).toHaveBeenCalledTimes(1))

    setActiveNode(2, 'node-b')
    await waitFor(() => expect(h.getAntizapretSettings).toHaveBeenCalledTimes(2))

    await act(async () => {
      forNodeB.resolve(settingsFor(2, 'b'))
    })
    const marker = (await screen.findByLabelText('Метка')) as HTMLInputElement
    expect(marker.value).toBe('b')

    // Ответ узла A приходит, когда на экране уже узел B.
    await act(async () => {
      forNodeA.resolve(settingsFor(1, 'a'))
    })
    expect(((screen.getByLabelText('Метка') as HTMLInputElement)).value).toBe('b')

    fireEvent.change(screen.getByLabelText('Метка'), { target: { value: 'edited-on-b' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(h.updateAntizapretSettings).toHaveBeenCalledWith({ node_marker: 'edited-on-b' }),
    )
  })

  it('не заполняет форму и не даёт сохранить, если ответ относится к другому активному узлу', async () => {
    // Активный узел переключили в другой вкладке: ответ сервера — про узел 1, экран — про узел 2.
    h.nodes = { ...h.nodes, activeNode: { ...h.nodes.activeNode, id: 2, name: 'node-b' } }
    h.getAntizapretSettings.mockResolvedValue(settingsFor(1, 'a'))

    renderTab()

    expect(await screen.findByText('Активный узел сменился — обновите настройки')).not.toBeNull()
    expect(screen.queryByLabelText('Метка')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Сохранить' })).toBeNull()
    expect(h.updateAntizapretSettings).not.toHaveBeenCalled()
  })
})
