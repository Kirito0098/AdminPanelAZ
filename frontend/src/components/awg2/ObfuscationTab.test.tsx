// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status = 0
  },
  getAwg2Obfuscation: vi.fn(),
  applyAwg2Obfuscation: vi.fn(),
  regenerateAwg2Obfuscation: vi.fn(),
}))
const notifications = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))
const progress = vi.hoisted(() => ({ trackBackgroundTask: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: { id: 1 } }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notifications }))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => void | Promise<void> }) => {
      void options.onConfirm?.()
    },
    dialogProps: null,
  }),
}))
vi.mock('@/components/shared/ConfirmDialog', () => ({ ConfirmDialogHost: () => null }))

import ObfuscationTab from './ObfuscationTab'

beforeEach(() => {
  api.getAwg2Obfuscation.mockReset()
  api.applyAwg2Obfuscation.mockReset()
  api.regenerateAwg2Obfuscation.mockReset()
  notifications.success.mockReset()
  notifications.error.mockReset()
  notifications.warning.mockReset()
  progress.trackBackgroundTask.mockReset()
})

afterEach(cleanup)

describe('ObfuscationTab: ошибка загрузки профиля', () => {
  it('показывает ошибку с повтором и не выдаёт ошибку за отсутствие профиля', async () => {
    api.getAwg2Obfuscation.mockRejectedValueOnce(new Error('Агент узла недоступен'))
    render(<ObfuscationTab health={{ installed: true }} />)

    expect(await screen.findByText('Не удалось загрузить профиль обфускации')).toBeTruthy()
    expect(screen.getByText('Агент узла недоступен')).toBeTruthy()
    expect(screen.queryByText('Профиль ещё не сгенерирован на узле.')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Применить' })).toBeNull()

    api.getAwg2Obfuscation.mockResolvedValue({
      preset: 'medium',
      template: 'web',
      fp: 'chrome',
      mtu: 1280,
      host: 'yandex.ru',
      params: { Jc: '4' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    await waitFor(() => expect(api.getAwg2Obfuscation).toHaveBeenCalledTimes(2))
    expect(await screen.findByRole('button', { name: 'Применить' })).toBeTruthy()
    expect(screen.queryByText('Не удалось загрузить профиль обфускации')).toBeNull()
  })
})

describe('ObfuscationTab: поля формы следуют за профилем', () => {
  it('очищает mtu и host, когда сервер вернул пустые значения', async () => {
    api.getAwg2Obfuscation.mockResolvedValueOnce({
      preset: 'medium',
      template: 'web',
      fp: 'chrome',
      mtu: 1280,
      host: 'yandex.ru',
      params: { Jc: '4' },
    })
    api.regenerateAwg2Obfuscation.mockResolvedValueOnce({
      preset: 'medium',
      template: 'web',
      fp: 'chrome',
      mtu: null,
      host: null,
      params: { Jc: '4' },
    })
    render(<ObfuscationTab health={{ installed: true }} />)

    const mtuInput = (await screen.findByLabelText('MTU (необязательно)')) as HTMLInputElement
    const hostInput = screen.getByLabelText('Хост (необязательно)') as HTMLInputElement
    expect(mtuInput.value).toBe('1280')
    expect(hostInput.value).toBe('yandex.ru')

    fireEvent.click(screen.getByRole('button', { name: 'Перегенерировать' }))

    await waitFor(() => expect(api.regenerateAwg2Obfuscation).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(mtuInput.value).toBe(''))
    expect(hostInput.value).toBe('')
  })
})
