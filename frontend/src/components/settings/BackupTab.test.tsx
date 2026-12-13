// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BackupTab from './BackupTab'
import type { BackupEntry, BackupSettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  createBackup: vi.fn(),
  deleteBackup: vi.fn(),
  deletePreRestoreSnapshot: vi.fn(),
  downloadBackup: vi.fn(),
  getBackupSettings: vi.fn(),
  getBackups: vi.fn(),
  getPreRestoreSnapshots: vi.fn(async () => []),
  restoreBackup: vi.fn(),
  rollbackToPreRestoreSnapshot: vi.fn(),
  updateBackupSettings: vi.fn(),
  uploadBackup: vi.fn(),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ withInline: (fn: () => Promise<unknown>) => fn() }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ isEnabled: () => true }) }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => Promise<void> | void }) => {
      void options.onConfirm?.()
    },
    dialogProps: { open: false },
  }),
}))

const settings: BackupSettings = {
  auto_backup_enabled: false,
  auto_backup_days: 7,
  telegram_on_backup: false,
  backup_az_enabled: false,
  backup_awg2_enabled: false,
  retention_count: 5,
  backup_password_set: false,
}

const entry: BackupEntry = {
  file_name: 'adminpanelaz_2026.tar.gz',
  size_bytes: 1024,
  created_at: '2026-12-13T00:00:00',
  components: ['db'],
  summary: 'ok',
}

beforeEach(() => {
  api.getBackupSettings.mockResolvedValue({ ...settings })
  api.getBackups.mockResolvedValue([{ ...entry }])
  api.restoreBackup.mockResolvedValue({ message: 'Восстановление запущено' })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('BackupTab restore', () => {
  it('reports success even when the follow-up list reload fails during restart', async () => {
    api.getBackups.mockResolvedValueOnce([{ ...entry }]).mockRejectedValue(new Error('502'))
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить' }))

    await waitFor(() => expect(api.restoreBackup).toHaveBeenCalledWith('adminpanelaz_2026.tar.gz', undefined))
    await waitFor(() => expect(notif.success).toHaveBeenCalled())
    expect(notif.error).not.toHaveBeenCalledWith(expect.stringMatching(/Ошибка восстановления/))
    expect(api.getBackups).toHaveBeenCalledTimes(1)
  })

  it('creates only one archive on a double click', async () => {
    let resolveCreate: (() => void) | undefined
    api.createBackup.mockReturnValue(
      new Promise<void>((resolve) => {
        resolveCreate = resolve
      }),
    )
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    const toggle = (await screen.findAllByRole('button', { name: 'Создать копию' }))[0]
    fireEvent.click(toggle)
    const createButtons = await screen.findAllByRole('button', { name: 'Создать копию' })
    const create = createButtons[createButtons.length - 1]
    fireEvent.click(create)
    fireEvent.click(create)
    expect(api.createBackup).toHaveBeenCalledTimes(1)

    resolveCreate?.()
    await waitFor(() => expect(api.createBackup).toHaveBeenCalledTimes(1))
  })
})
