// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import UnlockCodes from '@/tg-mini/pages/UnlockCodes'
import type { UnlockCodeRecord } from '@/types'

const code = (overrides: Partial<UnlockCodeRecord> = {}): UnlockCodeRecord => ({
  id: 3,
  code: 'UNLOCK-ABC',
  grant_days: 30,
  protocols: ['wireguard'],
  mode: 'single',
  max_redemptions: 1,
  code_expires_at: null,
  created_by_user_id: 1,
  created_at: '2026-12-12T10:00:00',
  revoked_at: null,
  ...overrides,
})

const api = vi.hoisted(() => ({
  createUnlockCode: vi.fn(),
  getUnlockCodes: vi.fn<() => Promise<UnlockCodeRecord[]>>(),
  revokeUnlockCode: vi.fn(async () => ({})),
}))

const ctx = vi.hoisted(() => ({ features: { openvpn: true, wireguard: true } }))

vi.mock('@/api/unlockCodes', () => api)
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({ features: ctx.features }),
}))

const confirmMock = vi.fn(() => false)

vi.stubGlobal('confirm', confirmMock)

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

beforeEach(() => {
  api.getUnlockCodes.mockResolvedValue([code()])
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('UnlockCodes copy', () => {
  it('uses the documented «Unlock-ключи» term and Russian mode labels', async () => {
    render(<UnlockCodes />)

    expect(await screen.findByText('Unlock-ключи')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Один клиент' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Несколько' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Single' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Multi' })).toBeNull()
    expect(screen.queryByText('Unlock-коды')).toBeNull()
  })
})

describe('UnlockCodes error state', () => {
  it('shows a retry and no empty state when the load fails', async () => {
    api.getUnlockCodes.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<UnlockCodes />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Пока нет unlock-ключей')).toBeNull()
  })
})

describe('UnlockCodes revoke', () => {
  it('revokes only after an in-app confirmation and never calls window.confirm', async () => {
    render(<UnlockCodes />)

    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать' }))
    expect(api.revokeUnlockCode).not.toHaveBeenCalled()
    expect(confirmMock).not.toHaveBeenCalled()

    expect(await screen.findByText('Отозвать ключ?')).toBeTruthy()
    expect(screen.getByText(/перестанет работать/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Отозвать ключ' }))

    await waitFor(() => expect(api.revokeUnlockCode).toHaveBeenCalledWith(3))
    expect(confirmMock).not.toHaveBeenCalled()
  })

  it('cancels the revoke confirmation without calling the API', async () => {
    render(<UnlockCodes />)

    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Отмена' }))

    expect(api.revokeUnlockCode).not.toHaveBeenCalled()
    expect(confirmMock).not.toHaveBeenCalled()
  })
})
