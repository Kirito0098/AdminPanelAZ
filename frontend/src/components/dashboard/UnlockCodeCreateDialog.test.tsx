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
  it('ошибка загрузки клиентов не выглядит как отсутствие клиентов', async () => {
    api.getConfigs.mockRejectedValue(new Error('boom'))

    renderDialog()

    await screen.findByText('Не удалось загрузить список клиентов')
    expect(screen.queryByText('Нет клиентов для выбора')).toBeNull()
    expect(api.notifyError).toHaveBeenCalledWith('Не удалось загрузить список клиентов')
  })

  it('не создаёт ключ со сроком жизни в прошлом', async () => {
    api.getConfigs.mockResolvedValue([])

    renderDialog()

    const expires = await screen.findByLabelText('Срок жизни кода')
    fireEvent.change(expires, { target: { value: '2020-01-01' } })
    fireEvent.submit(expires.closest('form') as HTMLFormElement)

    await waitFor(() =>
      expect(api.notifyError).toHaveBeenCalledWith('Срок жизни кода должен быть в будущем'),
    )
    expect(api.createUnlockCode).not.toHaveBeenCalled()
  })
})
