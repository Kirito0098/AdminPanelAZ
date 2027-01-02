// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { OpenVpnTuningState } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status = 0
  },
  getOpenVpnTuning: vi.fn(),
  applyOpenVpnTuning: vi.fn(),
  applyOpenVpnMtu: vi.fn(),
  applyOpenVpnDco: vi.fn(),
  applyOpenVpnProtocols: vi.fn(),
  applyOpenVpnPatch: vi.fn(),
}))

const notifications = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notifications }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => void | Promise<void> }) => {
      void options.onConfirm?.()
    },
    dialogProps: null,
  }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({ ConfirmDialogHost: () => null }))

import OpenVpnTuningCard from './OpenVpnTuningCard'

function tuningState(overrides: Partial<OpenVpnTuningState> = {}): OpenVpnTuningState {
  return {
    duplicate_cn: 'off',
    logs: 'off',
    dco: 'off',
    patch: { custom_binary: false, in_use: false },
    protocols: [{ unit: 'openvpn-server@antizapret-udp', enabled: true }],
    update_timer: true,
    confs: ['antizapret-udp.conf'],
    warnings: [],
    restarted: [],
    mtu_openvpn: 1420,
    mtu_wireguard: 1420,
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

beforeEach(() => {
  api.getOpenVpnTuning.mockReset()
  api.applyOpenVpnTuning.mockReset()
  api.applyOpenVpnMtu.mockReset()
  api.applyOpenVpnDco.mockReset()
  api.applyOpenVpnProtocols.mockReset()
  api.applyOpenVpnPatch.mockReset()
  notifications.success.mockReset()
  notifications.error.mockReset()
  notifications.warning.mockReset()
  progress.trackBackgroundTask.mockReset()
})

afterEach(cleanup)

describe('OpenVpnTuningCard: mixed/unknown', () => {
  it('разрешает выровнять mixed/unknown и не подставляет 1420 в mixed MTU', async () => {
    api.getOpenVpnTuning.mockResolvedValue(
      tuningState({
        duplicate_cn: 'mixed',
        logs: 'unknown',
        dco: 'mixed',
        mtu_openvpn: 'mixed',
        mtu_wireguard: null,
      }),
    )
    const page = render(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)

    await screen.findAllByRole('spinbutton')
    await waitFor(() => expect(api.getOpenVpnTuning).toHaveBeenCalledTimes(1))

    expect((screen.getByRole('button', { name: /DCO/ }) as HTMLButtonElement).disabled).toBe(false)
    page.rerender(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={1} />)
    expect((screen.getByRole('button', { name: 'Применить' }) as HTMLButtonElement).disabled).toBe(false)
    page.rerender(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)

    const mtuInputs = screen.getAllByRole('spinbutton') as HTMLInputElement[]
    expect(mtuInputs[0].value).toBe('')
    expect(mtuInputs[1].value).toBe('')
    expect((screen.getByRole('button', { name: 'Применить MTU' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('показывает ошибку валидации MTU и не отправляет недопустимое значение', async () => {
    api.getOpenVpnTuning.mockResolvedValue(tuningState())
    render(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)
    await waitFor(() => expect(api.getOpenVpnTuning).toHaveBeenCalled())

    const mtuInputs = screen.getAllByRole('spinbutton') as HTMLInputElement[]
    fireEvent.change(mtuInputs[0], { target: { value: '1500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Применить MTU' }))

    expect(api.applyOpenVpnMtu).not.toHaveBeenCalled()
    expect(mtuInputs[0].getAttribute('aria-invalid')).toBe('true')
  })
})

describe('OpenVpnTuningCard: HA-задача и блокировка на время действия', () => {
  it('отслеживает ha_task_id после применения MTU', async () => {
    api.getOpenVpnTuning.mockResolvedValue(tuningState())
    api.applyOpenVpnMtu.mockResolvedValue(tuningState({ mtu_openvpn: 1380, ha_task_id: 'ha-openvpn-1' }))
    render(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)
    await waitFor(() => expect(api.getOpenVpnTuning).toHaveBeenCalled())

    const mtuInputs = screen.getAllByRole('spinbutton') as HTMLInputElement[]
    fireEvent.change(mtuInputs[0], { target: { value: '1380' } })
    fireEvent.click(screen.getByRole('button', { name: 'Применить MTU' }))

    await waitFor(() => expect(api.applyOpenVpnMtu).toHaveBeenCalledWith({ openvpn: 1380 }))
    expect(progress.trackBackgroundTask).toHaveBeenCalledWith(
      'ha-openvpn-1',
      expect.objectContaining({ onComplete: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('блокирует контролы на время действия и сохраняет несохранённые переключатели', async () => {
    api.getOpenVpnTuning.mockResolvedValue(tuningState())
    const patch = deferred<OpenVpnTuningState>()
    api.applyOpenVpnPatch.mockReturnValue(patch.promise)
    api.applyOpenVpnMtu.mockResolvedValue(tuningState({ mtu_openvpn: 1380, logs: 'off' }))
    const page = render(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)
    await waitFor(() => expect(api.getOpenVpnTuning).toHaveBeenCalled())

    page.rerender(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={1} />)
    const switches = screen.getAllByRole('switch') as HTMLButtonElement[]
    fireEvent.click(switches[1])
    expect(switches[1].getAttribute('aria-checked')).toBe('true')

    page.rerender(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={2} />)
    fireEvent.click(screen.getByRole('button', { name: /Запустить/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: /Сборка…/ })).toBeTruthy())
    for (const control of screen.getAllByRole('switch') as HTMLButtonElement[]) {
      expect(control.disabled).toBe(true)
    }
    expect(
      (screen.getByRole('button', { name: 'Обновить состояние', hidden: true }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)

    patch.resolve(tuningState())
    await waitFor(() => expect((screen.getAllByRole('switch')[1] as HTMLButtonElement).disabled).toBe(false))

    const mtuInputs = screen.getAllByRole('spinbutton') as HTMLInputElement[]
    fireEvent.change(mtuInputs[0], { target: { value: '1380' } })
    fireEvent.click(screen.getByRole('button', { name: 'Применить MTU' }))

    await waitFor(() => expect(api.applyOpenVpnMtu).toHaveBeenCalled())
    page.rerender(<OpenVpnTuningCard activeNodeId={1} nodeName="node-a" tab={1} />)
    expect((screen.getAllByRole('switch')[1] as HTMLButtonElement).getAttribute('aria-checked')).toBe('true')
    const applyButtons = screen.getAllByRole('button', { name: 'Применить' })
    expect((applyButtons[0] as HTMLButtonElement).disabled).toBe(false)
  })
})
