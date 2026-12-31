// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import WarperHero from './WarperHero'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  postWarperToggle: vi.fn(async () => ({ message: 'AZ-WARP выключен' })),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))

const health = {
  installed: true,
  active: true,
  conflict_antizapret_warp: false,
} as WarperHealthResponse

afterEach(cleanup)

describe('WarperHero: выключение AZ-WARP', () => {
  it.each([true, false])(
    'спрашивает с именем узла, двойной клик не переключает дважды и шлёт желаемое состояние (active=%s)',
    async (active) => {
      api.postWarperToggle.mockClear()
      render(
        <MemoryRouter>
          <WarperHero
            health={{ ...health, active, dns_patch_orphaned: !active }}
            loading={false}
            nodeLabel="node-7"
            onRefresh={vi.fn()}
            onToggled={vi.fn()}
          />
        </MemoryRouter>,
      )
      const button = screen.getByRole('button', { name: /Выключить/i })

      fireEvent.click(button)
      expect(api.postWarperToggle).not.toHaveBeenCalled()
      const confirm = await screen.findByRole('button', { name: 'Выключить полностью' })
      expect(screen.getByRole('dialog').textContent).toContain('node-7')
      fireEvent.click(confirm)
      fireEvent.click(confirm)

      await waitFor(() => expect(api.postWarperToggle).toHaveBeenCalledTimes(1))
      expect(api.postWarperToggle).toHaveBeenCalledWith(false)
    },
  )
})
