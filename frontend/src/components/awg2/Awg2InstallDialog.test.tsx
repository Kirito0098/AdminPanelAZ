// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Awg2InstallDialog, {
  AWG2_MAX_LOG_LINES,
  appendLogLine,
  isStreamStalled,
} from './Awg2InstallDialog'
import type { Awg2InstallStreamEvent } from '@/types'

const api = vi.hoisted(() => ({
  openAwg2InstallStream: vi.fn(),
}))

vi.mock('@/api/client', () => api)

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

beforeEach(() => {
  api.openAwg2InstallStream.mockReset()
  vi.useFakeTimers()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('помощники лога установки AWG 2.0', () => {
  it('ограничивает лог последними N строками', () => {
    let lines: string[] = []
    for (let i = 0; i < AWG2_MAX_LOG_LINES + 50; i += 1) {
      lines = appendLogLine(lines, `line-${i}`)
    }
    expect(lines).toHaveLength(AWG2_MAX_LOG_LINES)
    expect(lines[0]).toBe(`line-50`)
    expect(lines[lines.length - 1]).toBe(`line-${AWG2_MAX_LOG_LINES + 49}`)
  })

  it('сторожевой таймер срабатывает только после паузы', () => {
    expect(isStreamStalled(0, 89_999)).toBe(false)
    expect(isStreamStalled(0, 90_000)).toBe(true)
  })
})

describe('Awg2InstallDialog доступность', () => {
  it('disabled не открывает диалог и не запускает поток', () => {
    render(<Awg2InstallDialog mode="install" triggerLabel="Установить AWG 2.0" disabled />)

    const trigger = screen.getByRole('button', { name: 'Установить AWG 2.0' }) as HTMLButtonElement
    expect(trigger.disabled).toBe(true)

    fireEvent.click(trigger)

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.openAwg2InstallStream).not.toHaveBeenCalled()
  })
})

describe('Awg2InstallDialog зависший поток', () => {
  it('даёт прервать просмотр, когда события замолчали', async () => {
    const close = vi.fn()
    api.openAwg2InstallStream.mockImplementation(
      (_options: unknown, onEvent: (event: Awg2InstallStreamEvent) => void) => {
        onEvent({ event: 'start', mode: 'install', argv: ['install.sh'] })
        for (let i = 0; i < 30; i += 1) {
          onEvent({ event: 'log', line: `step ${i}` })
        }
        return { close }
      },
    )

    render(<Awg2InstallDialog mode="install" triggerLabel="Установить AWG 2.0" />)
    fireEvent.click(screen.getByRole('button', { name: 'Установить AWG 2.0' }))

    const dialog = screen.getByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Установить AWG 2.0' }))

    expect(within(dialog).getByText(/step 29/)).toBeTruthy()
    expect(within(dialog).queryByText('Поток молчит')).toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(90_000)
    })

    expect(within(dialog).getByText('Поток молчит')).toBeTruthy()
    const abort = within(dialog).getByRole('button', { name: 'Прервать просмотр' })
    expect(abort.getAttribute('disabled')).toBeNull()

    fireEvent.click(abort)
    expect(close).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
