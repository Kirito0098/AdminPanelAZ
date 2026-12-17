// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

describe('UserAccountSection: сохранение входа в панель', () => {
  it('очищает пароль только после успешного сохранения', async () => {
    const loginUser = { ...user, panel_login_enabled: true } as unknown as UserProvisionSummary
    const onSave = vi
      .fn()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true)
    render(<UserAccountSection user={loginUser} onSave={onSave} onDelete={vi.fn()} />)

    const password = screen.getByLabelText('Сброс пароля') as HTMLInputElement
    fireEvent.change(password, { target: { value: 'new-secret' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    expect(password.value).toBe('new-secret')

    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(password.value).toBe(''))
  })
})

describe('UserAccountSection: удаление абонента без плана', () => {
  const ownerless = { ...user, client_base_name: null } as unknown as UserProvisionSummary

  it('по умолчанию удаляет конфиги с серверов', () => {
    const onDelete = vi.fn()
    render(<UserAccountSection user={ownerless} onSave={vi.fn()} onDelete={onDelete} />)

    fireEvent.click(screen.getByRole('button', { name: 'Удалить абонента' }))
    expect(
      screen.getByRole('checkbox', { name: 'Удалить конфиги с серверов' }).getAttribute('aria-checked'),
    ).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    expect(onDelete).toHaveBeenCalledWith(ownerless, { deleteConfigs: true })
  })

  it('с выключенной галочкой передаёт конфиги администратору', () => {
    const onDelete = vi.fn()
    render(<UserAccountSection user={ownerless} onSave={vi.fn()} onDelete={onDelete} />)

    fireEvent.click(screen.getByRole('button', { name: 'Удалить абонента' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Удалить конфиги с серверов' }))
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    expect(onDelete).toHaveBeenCalledWith(ownerless, { deleteConfigs: false })
  })

  it('не прячет выбор конфигов для абонента с планом', () => {
    render(<UserAccountSection user={user} onSave={vi.fn()} onDelete={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: 'Удалить абонента' }))

    expect(screen.queryByRole('checkbox', { name: 'Удалить конфиги с серверов' })).toBeNull()
  })
})
