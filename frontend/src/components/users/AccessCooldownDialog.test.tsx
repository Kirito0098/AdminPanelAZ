// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AccessCooldownDialog from './AccessCooldownDialog'
import type { CooldownSettings } from '@/api/users'

const usersApi = vi.hoisted(() => ({
  getRequestsCooldown: vi.fn<() => Promise<unknown>>(),
  updateRequestsCooldown: vi.fn<() => Promise<unknown>>(),
  releaseRequestsCooldown: vi.fn<() => Promise<unknown>>(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

function settings(name: string): CooldownSettings {
  return {
    hours: 24,
    total: 1,
    blocked: [
      {
        telegram_id: '123',
        name,
        until: '2026-12-13T00:00:00',
        request_type: 'sub',
      },
    ],
  } as unknown as CooldownSettings
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

beforeEach(() => {
  usersApi.getRequestsCooldown.mockReset()
  usersApi.updateRequestsCooldown.mockReset()
})

afterEach(cleanup)

describe('AccessCooldownDialog поиск', () => {
  it('пересекающиеся ответы: побеждает запрос с текущим фильтром', async () => {
    const staleQuery = deferred<CooldownSettings>()
    usersApi.getRequestsCooldown
      .mockResolvedValueOnce(settings('old-user'))
      .mockReturnValueOnce(staleQuery.promise)
      .mockResolvedValueOnce(settings('iv-user'))

    render(<AccessCooldownDialog open onOpenChange={() => {}} />)
    await screen.findByText('old-user')

    const input = screen.getByPlaceholderText(/Поиск по TG ID/)
    fireEvent.change(input, { target: { value: 'iv' } })
    await waitFor(() => expect(usersApi.getRequestsCooldown).toHaveBeenCalledTimes(2), {
      timeout: 2000,
    })

    // Второй фильтр уходит раньше, чем догоняет ответ первого фильтра.
    fireEvent.change(input, { target: { value: 'ivan' } })
    await waitFor(() => expect(usersApi.getRequestsCooldown).toHaveBeenCalledTimes(3), {
      timeout: 2000,
    })
    await act(async () => {
      staleQuery.resolve(settings('stale-iv'))
    })

    expect(screen.queryByText('stale-iv')).toBeNull()
    expect(screen.getByText('iv-user')).toBeTruthy()
  })

  it('после сохранения список перечитывается с текущим фильтром', async () => {
    usersApi.getRequestsCooldown.mockResolvedValue(settings('old-user'))
    usersApi.updateRequestsCooldown.mockResolvedValue(settings('old-user'))

    render(<AccessCooldownDialog open onOpenChange={() => {}} />)
    await screen.findByText('old-user')

    fireEvent.change(screen.getByPlaceholderText(/Поиск по TG ID/), { target: { value: 'Иван' } })
    await waitFor(
      () =>
        expect(usersApi.getRequestsCooldown).toHaveBeenLastCalledWith(
          expect.objectContaining({ q: 'Иван' }),
        ),
      { timeout: 2000 },
    )

    usersApi.getRequestsCooldown.mockClear()
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() => expect(usersApi.updateRequestsCooldown).toHaveBeenCalledWith(24))
    await waitFor(() =>
      expect(usersApi.getRequestsCooldown).toHaveBeenCalledWith(
        expect.objectContaining({ q: 'Иван' }),
      ),
    )
  })

  it('при сбое загрузки нет формы, которой можно сохранить чужой срок', async () => {
    usersApi.getRequestsCooldown.mockRejectedValue(new Error('сбой'))
    render(<AccessCooldownDialog open onOpenChange={() => {}} />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Сохранить' })).toBeNull()
  })
})
