// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { logoutApi } from './auth'
import { clearAccessToken } from '@/lib/accessToken'
import { clearWebSessionId, getWebSessionId, storeWebSessionId } from '@/lib/webSession'

beforeEach(() => {
  clearAccessToken()
  clearWebSessionId()
  storeWebSessionId('ws-1')
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  clearWebSessionId()
})

describe('logoutApi', () => {
  it('clears the tab web session id only after the server answers', async () => {
    let resolveFetch!: (response: Response) => void
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve
          }),
      ),
    )

    const pending = logoutApi()
    expect(getWebSessionId()).toBe('ws-1')

    resolveFetch(new Response(JSON.stringify({ message: 'Выход выполнен' }), { status: 200 }))
    await pending
    expect(getWebSessionId()).toBeNull()
  })

  it('keeps the tab web session id when logout fails and lets the caller see the error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))

    await expect(logoutApi()).rejects.toMatchObject({ status: 0 })
    expect(getWebSessionId()).toBe('ws-1')
  })

  it('aborts a logout request the server never answers and keeps the session', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const outcome = logoutApi().then(
      () => 'resolved',
      () => 'rejected',
    )
    await vi.advanceTimersByTimeAsync(15_000)
    expect(await Promise.race([outcome, Promise.resolve('pending')])).toBe('rejected')
    expect(getWebSessionId()).toBe('ws-1')
  })
})
