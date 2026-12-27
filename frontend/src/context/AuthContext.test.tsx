// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AuthProvider, useAuth } from './AuthContext'
import { clearAccessToken, getAccessToken, setAccessToken } from '@/lib/accessToken'
import { refreshAccessToken } from '@/api/http'
import { clearWebSessionId, storeWebSessionId } from '@/lib/webSession'
import type { User } from '@/types'

const api = vi.hoisted(() => ({
  getMe: vi.fn(),
  logoutApi: vi.fn(),
  login: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/api/http', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/http')>()
  return { ...actual, refreshAccessToken: vi.fn(async () => null) }
})
vi.mock('@/hooks/useSessionHeartbeat', () => ({ useSessionHeartbeat: vi.fn() }))

const alice = { id: 1, username: 'alice', role: 'admin', theme: 'dark', timezone: '' } as User

let auth: ReturnType<typeof useAuth> | null = null

function Consumer() {
  auth = useAuth()
  return <div data-testid="user">{auth.user?.username ?? 'anon'}</div>
}

function renderProvider() {
  return render(
    <AuthProvider>
      <Consumer />
    </AuthProvider>,
  )
}

beforeEach(() => {
  clearAccessToken()
  clearWebSessionId()
  localStorage.clear()
  setAccessToken('jwt')
  api.getMe.mockReset()
  api.getMe.mockResolvedValue(alice)
  api.logoutApi.mockReset()
  auth = null
})

afterEach(() => {
  cleanup()
  clearAccessToken()
  clearWebSessionId()
  vi.restoreAllMocks()
})

async function signedInProvider() {
  renderProvider()
  await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('alice'))
  return auth!
}

describe('AuthContext.logout', () => {
  it('keeps the user signed in until POST /auth/logout finishes', async () => {
    const ctx = await signedInProvider()
    let resolveLogout!: () => void
    api.logoutApi.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolveLogout = resolve
        }),
    )

    const pending = ctx.logout()
    expect(screen.getByTestId('user').textContent).toBe('alice')
    expect(getAccessToken()).toBe('jwt')

    resolveLogout()
    await pending
    await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('anon'))
    expect(getAccessToken()).toBeNull()
  })

  it('stays signed in and surfaces the failure when logout cannot reach the server', async () => {
    const ctx = await signedInProvider()
    api.logoutApi.mockRejectedValue(new Error('network'))

    await expect(ctx.logout()).rejects.toThrow('network')
    expect(screen.getByTestId('user').textContent).toBe('alice')
    expect(getAccessToken()).toBe('jwt')
  })

  it('clears the local session after a successful logout', async () => {
    const ctx = await signedInProvider()
    storeWebSessionId('ws-1')
    localStorage.setItem('token', 'legacy')
    api.logoutApi.mockResolvedValue(undefined)

    await ctx.logout()

    await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('anon'))
    expect(getAccessToken()).toBeNull()
    expect(localStorage.getItem('token')).toBeNull()
  })
})

describe('AuthContext: возврат на вкладку', () => {
  it('обновляет сессию, только когда токену больше 10 минут', async () => {
    await signedInProvider()
    const now = Date.now()
    const clock = vi.spyOn(Date, 'now')
    vi.mocked(refreshAccessToken).mockClear()

    clock.mockReturnValue(now + 9 * 60_000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(refreshAccessToken).not.toHaveBeenCalled()

    clock.mockReturnValue(now + 11 * 60_000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(refreshAccessToken).toHaveBeenCalledTimes(1)

    // Часы устройства перевели назад: возрасту верить нельзя.
    clock.mockReturnValue(now - 60 * 60_000)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(refreshAccessToken).toHaveBeenCalledTimes(2)
  })
})
