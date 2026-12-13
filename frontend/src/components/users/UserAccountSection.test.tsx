// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UserAccountSection from './UserAccountSection'
import type { UserProvisionSummary } from '@/types'

vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))
vi.mock('@/api/users', () => ({ createUserTelegramLinkCode: vi.fn() }))

const user = {
  id: 1,
  username: 'someone',
  role: 'user',
  client_base_name: 'someone',
  plan_config_indexes: [],
  desired_protocols: [],
  panel_login_enabled: false,
  provision_state: 'active',
  access_until: null,
  node_ids: [1],
  config_quota: null,
  note: 'заметка',
  telegram_id: null,
} as unknown as UserProvisionSummary

afterEach(cleanup)

describe('UserAccountSection: заметка', () => {
  it('ограничивает заметку той же длиной, что и сервер', () => {
    render(<UserAccountSection user={user} onSave={vi.fn()} onDelete={vi.fn()} />)

    const note = screen.getByPlaceholderText(/Например: оплатил/) as HTMLTextAreaElement
    expect(note.maxLength).toBe(2000)
  })
})
