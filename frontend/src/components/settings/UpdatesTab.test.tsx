// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UpdatesTab from './UpdatesTab'
import { MemoryRouter } from 'react-router-dom'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getActionLogs: vi.fn(async () => []),
  checkSystemUpdates: vi.fn(),
  getLatestChangelog: vi.fn(),
  getServerConfigPreview: vi.fn(),
  applySystemUpdate: vi.fn(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true, isSettingsTabEnabled: () => true }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))
vi.mock('@/context/ProgressContext', () => ({
  useBackgroundTaskState: () => ({ backgroundTaskPolling: false }),
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
}))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({ confirm: vi.fn(), dialogProps: {} }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({
  ConfirmDialogHost: () => null,
}))
const UP_TO_DATE = {
  updates_available: false,
  commits_behind: 0,
  local_hash: 'aaaa1111bbbb2222',
  remote_hash: 'aaaa1111bbbb2222',
}

beforeEach(() => {
  api.checkSystemUpdates.mockResolvedValue(UP_TO_DATE)
  api.getLatestChangelog.mockResolvedValue(null)
  api.getServerConfigPreview.mockResolvedValue({ pending: 0 })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('UpdatesTab re-check', () => {
  it('distinguishes a failed server preview from zero pending steps and clears the alert on retry', async () => {
    api.getServerConfigPreview.mockRejectedValueOnce(new api.ApiError('502'))
    render(
      <MemoryRouter>
        <UpdatesTab />
      </MemoryRouter>,
    )
    const alert = await screen.findByRole('alert')
    expect(alert.querySelector('a')?.getAttribute('href')).toBe('/settings/tests?tab=server')
    fireEvent.click(screen.getByRole('button'))
    await waitFor(() => expect(api.getServerConfigPreview).toHaveBeenCalledTimes(2))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(api.applySystemUpdate).not.toHaveBeenCalled()
  })

  it('initial load uses the cached status call', async () => {
    render(
      <MemoryRouter>
        <UpdatesTab />
      </MemoryRouter>,
    )

    await waitFor(() => expect(api.checkSystemUpdates).toHaveBeenCalledTimes(1))
    expect(api.checkSystemUpdates.mock.calls[0]).toEqual([false])
  })

  it('the "Проверить снова" button forces a fresh git check', async () => {
    render(
      <MemoryRouter>
        <UpdatesTab />
      </MemoryRouter>,
    )
    await waitFor(() => expect(api.checkSystemUpdates).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole('button', { name: /Проверить снова/ }))

    await waitFor(() => expect(api.checkSystemUpdates).toHaveBeenCalledTimes(2))
    expect(api.checkSystemUpdates.mock.calls[1]).toEqual([true])
    expect(notif.error).not.toHaveBeenCalled()
  })

  it('a failed check is not shown as an up-to-date version', async () => {
    api.checkSystemUpdates.mockRejectedValue(new api.ApiError('Сеть недоступна'))
    render(
      <MemoryRouter>
        <UpdatesTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Сеть недоступна')).toBeTruthy()
    expect(screen.queryByText('Актуальная версия')).toBeNull()
  })

  it('offers to finish an update that broke after the code was switched', async () => {
    api.checkSystemUpdates.mockResolvedValue({ ...UP_TO_DATE, update_incomplete: true })
    render(
      <MemoryRouter>
        <UpdatesTab />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('button', { name: 'Завершить обновление' })).toBeTruthy()
    expect(screen.queryByText('Актуальная версия')).toBeNull()
  })
})
