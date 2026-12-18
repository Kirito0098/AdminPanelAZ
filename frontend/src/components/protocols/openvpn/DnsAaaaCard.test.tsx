// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status = 0
  },
  getDnsAaaa: vi.fn(),
  setDnsAaaa: vi.fn(),
}))
const notifications = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notifications }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => void | Promise<void> }) => {
      void options.onConfirm?.()
    },
    dialogProps: null,
  }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({ ConfirmDialogHost: () => null }))

import DnsAaaaCard from './DnsAaaaCard'

beforeEach(() => {
  api.getDnsAaaa.mockReset()
  api.setDnsAaaa.mockReset()
  notifications.success.mockReset()
  notifications.error.mockReset()
  notifications.warning.mockReset()
})

afterEach(cleanup)

describe('DnsAaaaCard: HA-репликация', () => {
  it('показывает предупреждения репликации после переключения AAAA', async () => {
    api.getDnsAaaa.mockResolvedValue({ antizapret: 'zero', vpn: 'zero', warnings: [] })
    api.setDnsAaaa.mockResolvedValue({
      antizapret: 'nodata',
      vpn: 'zero',
      warnings: ['Реплика «replica»: node offline'],
    })
    render(<DnsAaaaCard activeNodeId={1} />)
    await waitFor(() => expect(api.getDnsAaaa).toHaveBeenCalled())

    const switches = screen.getAllByRole('switch') as HTMLButtonElement[]
    fireEvent.click(switches[0])

    await waitFor(() => expect(api.setDnsAaaa).toHaveBeenCalledWith('antizapret', true))
    expect(await screen.findByText('HA-синхронизация: предупреждения')).toBeTruthy()
    expect(screen.getByText('Реплика «replica»: node offline')).toBeTruthy()
    expect(notifications.warning).toHaveBeenCalledWith('Реплика «replica»: node offline')
  })
})
