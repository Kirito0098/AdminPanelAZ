// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  getNodeOpenVpnMultihome: vi.fn(),
  putNodeOpenVpnMultihome: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => {
  const value = { success: vi.fn(), error: vi.fn(), warning: vi.fn() }
  return { useNotifications: () => value }
})
vi.mock('@/components/proxy/RemoteHostsCard', () => ({ default: () => null }))
vi.mock('./DnsAaaaCard', () => ({ default: () => null }))
vi.mock('./DnsServersCard', () => ({ default: () => null }))
vi.mock('./OpenVpnTuningCard', () => ({ default: () => null }))
vi.mock('./OpenVpnBufferGuardCard', () => ({ default: () => null }))

import { MemoryRouter } from 'react-router-dom'
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: { id: 7 }, syncGroups: [] }) }))
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ isEnabled: () => true }) }))
import OpenVpnPanelTab from './OpenVpnPanelTab'

afterEach(cleanup)

it('пропавший multihome возвращается только после подтверждения: это перезапуск OpenVPN', async () => {
  api.getNodeOpenVpnMultihome.mockResolvedValue({ enabled: true, on_disk: false, warnings: [] })
  api.putNodeOpenVpnMultihome.mockResolvedValue({ enabled: true, on_disk: true, warnings: [] })
  render(
    <MemoryRouter>
      <OpenVpnPanelTab activeNodeId={7} />
    </MemoryRouter>,
  )

  fireEvent.click(await screen.findByRole('button', { name: 'Восстановить' }))
  const dialog = await screen.findByRole('dialog')
  expect(api.putNodeOpenVpnMultihome).not.toHaveBeenCalled()

  const confirm = Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent === 'Восстановить')
  fireEvent.click(confirm as HTMLButtonElement)
  await waitFor(() => expect(api.putNodeOpenVpnMultihome).toHaveBeenCalledWith(7, true))
})
