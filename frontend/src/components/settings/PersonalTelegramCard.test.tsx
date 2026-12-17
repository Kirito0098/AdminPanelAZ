// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PersonalTelegramCard from './PersonalTelegramCard'
import type { User } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  getTelegramBotInfo: vi.fn(async () => ({ bot_username: '', bot_url: '' })),
  getTelegramLinkCode: vi.fn(),
  updateUser: vi.fn(),
}))
const auth = vi.hoisted(() => ({
  refreshUser: vi.fn(async () => {}),
  user: { id: 1, role: 'admin', telegram_id: '12345' } as unknown as User,
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/components/telegram/TelegramLinkCodeForm', () => ({ default: () => null }))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: auth.user, refreshUser: auth.refreshUser }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ isEnabled: () => true }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

beforeEach(() => {
  api.updateUser.mockResolvedValue({})
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('PersonalTelegramCard unlink', () => {
  it('reports success when the profile refresh fails after the unlink', async () => {
    auth.refreshUser.mockRejectedValueOnce(new Error('500'))
    render(<PersonalTelegramCard />)

    fireEvent.click(screen.getByRole('button', { name: 'Отвязать' }))

    await waitFor(() => expect(notif.success).toHaveBeenCalledWith('Telegram отвязан от аккаунта'))
    expect(notif.error).not.toHaveBeenCalled()
    expect(notif.warning).toHaveBeenCalled()
  })
})
