// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getConfigs: vi.fn<() => Promise<unknown[]>>(),
  createUnlockCode: vi.fn(),
  notifyError: vi.fn(),
}))

vi.mock('@/api/configs', () => ({ getConfigs: api.getConfigs }))
vi.mock('@/api/unlockCodes', () => ({ createUnlockCode: api.createUnlockCode }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), warning: vi.fn(), error: api.notifyError }),
}))

import UnlockCodeCreateDialog from '@/components/dashboard/UnlockCodeCreateDialog'

function renderDialog() {
  return render(<UnlockCodeCreateDialog open onOpenChange={vi.fn()} />)
}

beforeEach(() => {
  api.getConfigs.mockReset()
  api.createUnlockCode.mockReset()
  api.notifyError.mockReset()
})

afterEach(cleanup)

describe('UnlockCodeCreateDialog', () => {
  it('возврат от выданного ключа к форме не отправляет её повторно', async () => {
    api.getConfigs.mockResolvedValue([])
    api.createUnlockCode.mockResolvedValue({
      code: 'example-code', mode: 'single', grant_days: 30, max_redemptions: 1, protocols: ['openvpn'],
    })
    const scroll = HTMLElement.prototype.scrollIntoView
    HTMLElement.prototype.scrollIntoView = vi.fn()
    try {
      renderDialog()
      fireEvent.click(document.querySelector('form button[type="submit"]')!)
      await screen.findByText('example-code')
      fireEvent.click(document.querySelector('form > div:last-child > button:last-child')!)
      await waitFor(() => expect(document.activeElement?.id).toBe('unlock-grant-days'))
      expect(api.createUnlockCode).toHaveBeenCalledTimes(1)
    } finally {
      HTMLElement.prototype.scrollIntoView = scroll
    }
  })

  it('ошибка загрузки клиентов не выглядит как отсутствие клиентов', async () => {
    api.getConfigs.mockRejectedValue(new Error('boom'))

    renderDialog()

    await screen.findByText('Не удалось загрузить список клиентов')
    expect(screen.queryByText('Нет клиентов для выбора')).toBeNull()
    expect(api.notifyError).toHaveBeenCalled()
  })

  it('не создаёт ключ со сроком жизни в прошлом', async () => {
    api.getConfigs.mockResolvedValue([])

    renderDialog()

    const expires = document.getElementById('unlock-code-expires')!
    fireEvent.click(expires)
    fireEvent.click(document.querySelector('[data-calendar-focus]')!)
    // Дата могла истечь, пока форма оставалась открытой.
    const now = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 3 * 86400000)
    try {
      fireEvent.submit(expires.closest('form') as HTMLFormElement)
    } finally {
      now.mockRestore()
    }

    await waitFor(() => expect(api.notifyError).toHaveBeenCalled())
    expect(api.createUnlockCode).not.toHaveBeenCalled()
  })
})
