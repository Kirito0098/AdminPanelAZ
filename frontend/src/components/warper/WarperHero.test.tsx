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

describe('WarperHero: тумблер AZ-WARP', () => {
  it('двойной клик не переключает дважды и шлёт желаемое состояние', async () => {
    render(
      <MemoryRouter>
        <WarperHero health={health} loading={false} nodeLabel="node" onRefresh={vi.fn()} onToggled={vi.fn()} />
      </MemoryRouter>,
    )
    const button = screen.getByRole('button', { name: /Выключить/i })

    fireEvent.click(button)
    fireEvent.click(button)

    await waitFor(() => expect(api.postWarperToggle).toHaveBeenCalledTimes(1))
    expect(api.postWarperToggle).toHaveBeenCalledWith(false)
  })

  it('на HA-реплике переключатель заблокирован', () => {
    render(
      <MemoryRouter>
        <WarperHero
          health={health}
          loading={false}
          nodeLabel="node"
          readonly
          onRefresh={vi.fn()}
          onToggled={vi.fn()}
        />
      </MemoryRouter>,
    )

    expect((screen.getByRole('button', { name: /Выключить/i }) as HTMLButtonElement).disabled).toBe(true)
  })
})
