// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BackupTab from './BackupTab'
import RestoreBackupDialog from './RestoreBackupDialog'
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
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNode: { id: 7, name: 'berlin', node_kind: 'vpn' },
    nodes: [
      { id: 7, name: 'berlin', node_kind: 'vpn', status: 'online' },
      { id: 8, name: 'proxy', node_kind: 'proxy', status: 'online' },
      { id: 9, name: 'offline', node_kind: 'vpn', status: 'offline' },
      { id: 10, name: 'replica', node_kind: 'vpn', status: 'online' },
    ],
    syncGroupsLoaded: true,
    syncGroups: [{ primary_node_id: 7, replica_node_ids: [10] }],
  }),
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

describe('BackupTab load failure', () => {
  it('shows the error and a retry instead of an empty backup list', async () => {
    api.getBackups.mockRejectedValueOnce(new api.ApiError('Сервис недоступен'))
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Не удалось загрузить резервные копии')).toBeTruthy()
    expect(screen.getByText('Сервис недоступен')).toBeTruthy()
    expect(screen.queryByText('Копий пока нет')).toBeNull()
    expect(screen.queryByText('Авто-копия')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('adminpanelaz_2026.tar.gz')).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить резервные копии')).toBeNull()
  })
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
    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить и перезапустить' }))

    await waitFor(() => expect(api.restoreBackup).toHaveBeenCalledWith('adminpanelaz_2026.tar.gz', {}))
    await waitFor(() => expect(notif.success).toHaveBeenCalled())
    expect(notif.error).not.toHaveBeenCalled()
    expect(api.getBackups).toHaveBeenCalledTimes(1)
  })

  it('shows a warning instead of success when restore reports overlay warnings', async () => {
    api.restoreBackup.mockResolvedValueOnce({
      message: 'Восстановление выполнено. Панель будет перезапущена через несколько секунд.',
      detail: { warnings: ['Списки AntiZapret не восстановлены на VPN-узле: node offline'] },
    })
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить и перезапустить' }))

    await waitFor(() => expect(api.restoreBackup).toHaveBeenCalledWith('adminpanelaz_2026.tar.gz', {}))
    await waitFor(() =>
      expect(notif.warning).toHaveBeenCalledWith(expect.stringContaining('Списки AntiZapret не восстановлены')),
    )
    expect(notif.success).not.toHaveBeenCalled()
  })

  it('shows a warning when upload-and-restore reports overlay warnings', async () => {
    api.uploadBackup.mockResolvedValueOnce({ ...entry })
    api.restoreBackup.mockResolvedValueOnce({
      message: 'Восстановление выполнено.',
      detail: { warnings: ['Слой AWG 2.0 не применён после восстановления: awg-quick failed'] },
    })
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Загрузить и восстановить' }))
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, {
      target: {
        files: [new File(['x'], 'adminpanelaz_2026.tar.gz', { type: 'application/gzip' })],
      },
    })

    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить и перезапустить' }))
    await waitFor(() => expect(api.restoreBackup).toHaveBeenCalled())
    await waitFor(() => expect(notif.warning).toHaveBeenCalledWith(expect.stringContaining('Слой AWG 2.0 не применён')))
    expect(notif.success).not.toHaveBeenCalled()
  })

  it('sends the lists to the node they were taken from and asks when that node is unknown', async () => {
    const withLists = { ...entry, components: ['db', 'configs'], node_name: 'berlin' }
    api.getBackups.mockResolvedValue([
      { ...withLists, file_name: 'known.tar.gz', restore_node_id: 7 },
      { ...withLists, file_name: 'unknown.tar.gz', restore_node_id: null },
    ])
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    const [known, unknown] = await screen.findAllByRole('button', { name: 'Восстановить' })
    fireEvent.click(unknown)
    const blocked = await screen.findByRole('button', { name: 'Восстановить и перезапустить' })
    expect((blocked as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))

    fireEvent.click(known)
    fireEvent.click(await screen.findByRole('button', { name: 'Восстановить и перезапустить' }))
    await waitFor(() => expect(api.restoreBackup).toHaveBeenCalledWith('known.tar.gz', { nodeId: 7 }))
  })

  it.each([8, 9, 10, 99])('blocks restore to an ineligible saved node %i even on form submit', async (id) => {
    const onRestore = vi.fn()
    render(
      <RestoreBackupDialog
        entry={{ ...entry, components: ['db', 'awg2'], restore_node_id: id }}
        onClose={vi.fn()}
        onRestore={onRestore}
      />,
    )
    const dialog = await screen.findByRole('dialog')
    const form = dialog.querySelector('form')!
    expect(dialog.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(true)
    fireEvent.submit(form)
    expect(onRestore).not.toHaveBeenCalled()
  })

  it('creates only one archive on a double click', async () => {
    let resolveCreate: ((value: BackupEntry) => void) | undefined
    api.createBackup.mockReturnValue(
      new Promise<BackupEntry>((resolve) => {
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

    resolveCreate?.(entry)
    await waitFor(() => expect(api.createBackup).toHaveBeenCalledTimes(1))
  })
})

describe('BackupTab stats', () => {
  it('keeps the saved auto-backup state in the stats while the draft is unsaved', async () => {
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )
    await screen.findByText('adminpanelaz_2026.tar.gz')

    fireEvent.click(screen.getByText('Автоматические копии'))
    fireEvent.click(screen.getByLabelText('Авто-копия AdminPanel'))

    expect(screen.getByText('Выключена')).toBeTruthy()
    expect(screen.queryByText('Включена')).toBeNull()
  })

  it('warns when some layers did not get into the new copy', async () => {
    api.createBackup.mockResolvedValue({ ...entry, warnings: ['AWG 2.0: node down'] })
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )

    fireEvent.click((await screen.findAllByRole('button', { name: 'Создать копию' }))[0])
    const buttons = await screen.findAllByRole('button', { name: 'Создать копию' })
    fireEvent.click(buttons[buttons.length - 1])

    await waitFor(() => expect(notif.warning).toHaveBeenCalledWith(expect.stringContaining('AWG 2.0: node down')))
    expect(notif.success).not.toHaveBeenCalled()
  })

  it('creating a copy keeps the unsaved settings', async () => {
    api.createBackup.mockResolvedValue({})
    render(
      <MemoryRouter>
        <BackupTab />
      </MemoryRouter>,
    )
    await screen.findByText('adminpanelaz_2026.tar.gz')
    fireEvent.click(screen.getByText('Автоматические копии'))
    const toggle = screen.getByLabelText('Авто-копия AdminPanel')
    const before = toggle.getAttribute('aria-checked')
    fireEvent.click(toggle)

    fireEvent.click((await screen.findAllByRole('button', { name: 'Создать копию' }))[0])
    const buttons = await screen.findAllByRole('button', { name: 'Создать копию' })
    fireEvent.click(buttons[buttons.length - 1])

    await waitFor(() => expect(api.getBackups).toHaveBeenCalledTimes(2))
    expect(screen.getByLabelText('Авто-копия AdminPanel').getAttribute('aria-checked')).not.toBe(before)
    expect(api.getBackupSettings).toHaveBeenCalledTimes(1)
  })
})

it('requests a full VPN archive on the node route without fetching panel archives', async () => {
  api.createBackup.mockResolvedValueOnce({ ...entry })
  render(
    <MemoryRouter initialEntries={['/settings/backup?part=nodeBackup']}>
      <BackupTab />
    </MemoryRouter>,
  )
  const trigger = await screen.findByRole('button', { expanded: false })
  fireEvent.click(trigger)
  const action = screen
    .getAllByRole('button')
    .find((button) => button !== trigger && button.textContent === trigger.textContent)
  if (!action) throw new Error('Missing create action')
  fireEvent.click(action)
  await waitFor(() => expect(api.createBackup).toHaveBeenCalledWith(false, true, false, false))
  expect(api.getBackups).not.toHaveBeenCalled()
  expect(api.getPreRestoreSnapshots).not.toHaveBeenCalled()
})
