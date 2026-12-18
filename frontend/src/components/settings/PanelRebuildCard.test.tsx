// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PanelRebuildCard from './PanelRebuildCard'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  rebuildPanel: vi.fn(),
  getRebuildPreflight: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))
const confirmState = vi.hoisted(() => ({ options: null as null | { onConfirm: () => Promise<void> } }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm: () => Promise<void> }) => {
      confirmState.options = options
    },
    dialogProps: {},
  }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({ ConfirmDialogHost: () => null }))

const RISKY = { local_build_risky: true, mem_total_kb: 800_000, swap_total_kb: 0 }
const SAFE = { local_build_risky: false, mem_total_kb: 4_000_000, swap_total_kb: 2_000_000 }

beforeEach(() => {
  confirmState.options = null
  api.rebuildPanel.mockReset()
  api.rebuildPanel.mockResolvedValue({ task_id: 'task-1', message: 'Пересборка запущена' })
  api.getRebuildPreflight.mockReset()
  api.getRebuildPreflight.mockResolvedValue(SAFE)
  notif.error.mockReset()
  notif.warning.mockReset()
})

afterEach(cleanup)

describe('PanelRebuildCard: мало RAM/swap', () => {
  it('на слабом сервере предупреждает и даёт явное согласие «Собрать всё равно»', async () => {
    api.getRebuildPreflight.mockResolvedValue(RISKY)
    render(<PanelRebuildCard />)

    expect(await screen.findByText('Мало RAM/swap для локальной сборки')).toBeTruthy()
    const consent = screen.getByLabelText('Собрать всё равно на сервере')

    fireEvent.click(consent)
    fireEvent.click(screen.getByRole('button', { name: 'Переустановить и перезапустить' }))
    await waitFor(() => expect(confirmState.options).not.toBeNull())
    await confirmState.options?.onConfirm()

    expect(api.rebuildPanel).toHaveBeenCalledWith(true)
  })

  it('без согласия переустановка не разрешает локальную сборку', async () => {
    api.getRebuildPreflight.mockResolvedValue(RISKY)
    render(<PanelRebuildCard />)

    await screen.findByText('Мало RAM/swap для локальной сборки')
    fireEvent.click(screen.getByRole('button', { name: 'Переустановить и перезапустить' }))
    await waitFor(() => expect(confirmState.options).not.toBeNull())
    await confirmState.options?.onConfirm()

    expect(api.rebuildPanel).toHaveBeenCalledWith(false)
  })

  it('на сервере с запасом памяти предупреждения нет', async () => {
    render(<PanelRebuildCard />)

    await waitFor(() => expect(api.getRebuildPreflight).toHaveBeenCalled())
    expect(screen.queryByText('Мало RAM/swap для локальной сборки')).toBeNull()
  })

  it('недоступная предпроверка не ломает карточку', async () => {
    api.getRebuildPreflight.mockRejectedValue(new Error('offline'))
    render(<PanelRebuildCard />)

    expect(
      screen.getByRole('button', { name: 'Переустановить и перезапустить' }),
    ).toBeTruthy()
  })
})
