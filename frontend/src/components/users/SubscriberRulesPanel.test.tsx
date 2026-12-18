// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SubscriberRulesPanel from './SubscriberRulesPanel'
import { FULL_VISIBLE_VPN_POLICY } from '@/components/settings/VpnVisibilityPolicyEditor'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getUserVpnVisibilityDefault: vi.fn<() => Promise<unknown>>(),
  setUserVpnVisibilityDefault: vi.fn<() => Promise<unknown>>(),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

function openPolicyEditor() {
  fireEvent.click(screen.getByText('Правила для абонентов'))
  fireEvent.click(screen.getByText('Видимость VPN-профилей по умолчанию'))
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('SubscriberRulesPanel: сбой загрузки умолчания видимости', () => {
  it('не позволяет сохранить выдуманное «все видимы» и не рисует бейдж', async () => {
    api.getUserVpnVisibilityDefault.mockRejectedValueOnce(new api.ApiError('Панель недоступна', 502))

    render(<SubscriberRulesPanel />)
    openPolicyEditor()

    expect(await screen.findByText('Не удалось загрузить умолчание видимости')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect((screen.getByRole('button', { name: /Сохранить умолчание/ }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText(/видимость: /)).toBeNull()
  })

  it('«Повторить» возвращает редактор и кнопку сохранения', async () => {
    api.getUserVpnVisibilityDefault
      .mockRejectedValueOnce(new api.ApiError('Панель недоступна', 502))
      .mockResolvedValueOnce({ policy: FULL_VISIBLE_VPN_POLICY })

    render(<SubscriberRulesPanel />)
    openPolicyEditor()

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect((await screen.findByRole('button', { name: /Сохранить умолчание/ }) as HTMLButtonElement).disabled).toBe(
      false,
    )
    expect(screen.getByText('видимость: все')).toBeTruthy()
    expect(api.getUserVpnVisibilityDefault).toHaveBeenCalledTimes(2)
  })
})
