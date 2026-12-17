// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RoutesTab from './RoutesTab'
import type { Awg2HealthResponse, Awg2RoutesRefreshResponse } from '@/types'

const api = vi.hoisted(() => ({
  refreshAwg2ClientRoutes: vi.fn(),
}))

vi.mock('@/api/client', () => api)

const notifications = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}))

vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notifications,
}))

const progress = vi.hoisted(() => ({
  trackBackgroundTask: vi.fn(),
}))

vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => progress,
}))

vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => void | Promise<void> }) => {
      void options.onConfirm?.()
    },
    dialogProps: null,
  }),
}))

vi.mock('@/components/shared/ConfirmDialog', () => ({
  ConfirmDialogHost: () => null,
}))

const HEALTH: Awg2HealthResponse = { installed: true }

function routesResponse(overrides: Partial<Awg2RoutesRefreshResponse>): Awg2RoutesRefreshResponse {
  return {
    dry_run: true,
    routes: ['10.0.0.0/8'],
    clients: [{ name: 'alice', changed: true, added: ['1.1.1.0/24'], removed: [] }],
    summary: { total: 1, updated: 1, unchanged: 0, failed: 0, routes: 1 },
    ...overrides,
  }
}

beforeEach(() => {
  api.refreshAwg2ClientRoutes.mockReset()
  notifications.success.mockReset()
  notifications.error.mockReset()
  progress.trackBackgroundTask.mockReset()
})

afterEach(cleanup)

describe('RoutesTab: результат HA', () => {
  it('показывает ошибки HA и отслеживает фоновую задачу синхронизации', async () => {
    api.refreshAwg2ClientRoutes
      .mockResolvedValueOnce(routesResponse({ dry_run: true }))
      .mockResolvedValueOnce(
        routesResponse({
          dry_run: false,
          ha: {
            attempted: true,
            queued: true,
            task_id: 'awg2-ha-1',
            errors: [{ node_name: 'replica-1', error: 'node offline' }],
          },
        }),
      )
      .mockResolvedValueOnce(
        routesResponse({
          dry_run: true,
          clients: [{ name: 'alice', changed: false, added: [], removed: [] }],
          summary: { total: 1, updated: 0, unchanged: 1, failed: 0, routes: 1 },
        }),
      )

    render(<RoutesTab health={HEALTH} />)

    const applyButton = await screen.findByRole('button', { name: 'Обновить маршруты' })
    await waitFor(() => expect((applyButton as HTMLButtonElement).disabled).toBe(false))

    fireEvent.click(applyButton)

    expect(await screen.findByText('HA-синхронизация: предупреждения')).toBeTruthy()
    expect(screen.getByText('replica-1: node offline')).toBeTruthy()
    expect(progress.trackBackgroundTask).toHaveBeenCalledWith(
      'awg2-ha-1',
      expect.objectContaining({
        onComplete: expect.any(Function),
        onError: expect.any(Function),
      }),
    )
  })
})
