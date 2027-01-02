import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch, apiFetchAtBase, apiFetchResponse, refreshAccessToken } from './http'
import * as accessToken from '@/lib/accessToken'
import { getActiveNode } from './nodes'
import { createActiveNodeTracker, onActiveNodeChanged, setChoosesOwnNode, setExpectedNodeId } from '@/lib/expectedNode'
import { onSessionLost } from '@/lib/sessionLost'
import * as webSession from '@/lib/webSession'

describe('refreshAccessToken mutex', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('dedupes concurrent refresh into one fetch', async () => {
    let resolves!: (v: Response) => void
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((r) => {
          resolves = r
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const p1 = refreshAccessToken()
    const p2 = refreshAccessToken()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    resolves(
      new Response(JSON.stringify({ access_token: 't1' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    await expect(Promise.all([p1, p2])).resolves.toEqual(['t1', 't1'])
  })
})

describe('refreshAccessToken keeps the web session id', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('stores web_session_id returned by /auth/refresh', async () => {
    vi.spyOn(accessToken, 'setAccessToken').mockImplementation(() => {})
    const storeSpy = vi.spyOn(webSession, 'storeWebSessionId').mockImplementation(() => {})
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ access_token: 't1', web_session_id: 'sess-1' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )

    await expect(refreshAccessToken()).resolves.toBe('t1')

    expect(storeSpy).toHaveBeenCalledWith('sess-1')
  })
})

describe('apiFetchAtBase session vs node-key auth', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('does not clear access token or call refresh on node-key 401', async () => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('valid-jwt')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Неверный API-ключ узла (заголовок X-Node-Key)' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetchAtBase('/api', '/configs', {}, true)).rejects.toMatchObject({
      status: 401,
    })
    expect(clearSpy).not.toHaveBeenCalled()
    // Only the original request — no /auth/refresh
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('on session 401 calls /auth/refresh once then retries the request', async () => {
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('old-jwt')
    vi.spyOn(accessToken, 'setAccessToken')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Неверный токен авторизации' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ access_token: 'new-jwt' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetchAtBase('/api', '/configs', {}, true)).resolves.toEqual({ ok: true })

    const refreshCalls = fetchMock.mock.calls.filter((call) =>
      String(call[0]).includes('/auth/refresh'),
    )
    expect(refreshCalls).toHaveLength(1)
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('502 with node-key detail does not trigger session refresh (Mikhail path)', async () => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('valid-jwt')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Неверный API-ключ узла (заголовок X-Node-Key)' }), {
        status: 502,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetchAtBase('/api', '/monitoring/overview', {}, true)).rejects.toMatchObject({
      status: 502,
    })
    expect(clearSpy).not.toHaveBeenCalled()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('/auth/refresh'))).toBe(
      false,
    )
  })

})

describe('refreshAccessToken keeps the session when the server is unavailable', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('clears the session only when the server refuses it', async () => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"detail":"expired"}', { status: 401 })))

    await expect(refreshAccessToken()).resolves.toBeNull()
    expect(clearSpy).toHaveBeenCalledTimes(1)
  })

  it.each([502, 429])('throws on %i without clearing the session', async (status) => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>Bad Gateway</html>', { status })))

    await expect(refreshAccessToken()).rejects.toMatchObject({ status })
    expect(clearSpy).not.toHaveBeenCalled()
  })

  it('turns a network error into ApiError(0) without clearing the session', async () => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))

    await expect(refreshAccessToken()).rejects.toMatchObject({ status: 0 })
    expect(clearSpy).not.toHaveBeenCalled()
  })

  it('aborts a refresh the server never answers and frees the shared lock', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const first = refreshAccessToken()
    const assertion = expect(first).rejects.toMatchObject({ status: 0 })
    await vi.runAllTimersAsync()
    await assertion

    fetchMock.mockImplementation(async () =>
      new Response(JSON.stringify({ access_token: 't2' }), { status: 200 }),
    )
    await expect(refreshAccessToken()).resolves.toBe('t2')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('apiFetch surfaces an unavailable refresh instead of a 401', async () => {
    const clearSpy = vi.spyOn(accessToken, 'clearAccessToken')
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('old-jwt')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(new Response('{"detail":"Not authenticated"}', { status: 401 }))
        .mockResolvedValueOnce(new Response('', { status: 502 })),
    )

    await expect(apiFetchAtBase('/api', '/configs', {}, true)).rejects.toMatchObject({ status: 502 })
    expect(clearSpy).not.toHaveBeenCalled()
  })
})

describe('final session loss is reported once for every caller', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('reports a refused refresh', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"detail":"expired"}', { status: 401 })))
    const listener = vi.fn()
    const unsubscribe = onSessionLost(listener)

    await expect(Promise.all([refreshAccessToken(), refreshAccessToken()])).resolves.toEqual([null, null])
    unsubscribe()

    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('does not report an unavailable server or a successful refresh', async () => {
    const listener = vi.fn()
    const unsubscribe = onSessionLost(listener)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('', { status: 502 })))
    await expect(refreshAccessToken()).rejects.toMatchObject({ status: 502 })
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')))
    await expect(refreshAccessToken()).rejects.toMatchObject({ status: 0 })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ access_token: 't' }), { status: 200 })),
    )
    await expect(refreshAccessToken()).resolves.toBe('t')
    unsubscribe()

    expect(listener).not.toHaveBeenCalled()
  })

  it('apiFetch reports the loss when the session cannot be renewed', async () => {
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('old-jwt')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(new Response('{"detail":"Not authenticated"}', { status: 401 }))
        .mockResolvedValueOnce(new Response('{"detail":"expired"}', { status: 401 })),
    )
    const listener = vi.fn()
    const unsubscribe = onSessionLost(listener)

    await expect(apiFetchAtBase('/api', '/configs', {}, true)).rejects.toMatchObject({ status: 401 })
    unsubscribe()

    expect(listener).toHaveBeenCalledTimes(1)
  })

})

describe('apiFetch renews the session on /auth paths except the sign-in flow', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  function json(body: unknown, status: number): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  }

  it.each(['/auth/me', '/auth/change-password'])(
    'refreshes and retries %s after a session 401',
    async (path) => {
      vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('old-jwt')
      vi.spyOn(accessToken, 'setAccessToken')
      vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(json({ detail: 'Неверный токен авторизации' }, 401))
        .mockResolvedValueOnce(json({ access_token: 'new-jwt' }, 200))
        .mockResolvedValueOnce(json({ ok: true }, 200))
      vi.stubGlobal('fetch', fetchMock)

      await expect(apiFetchAtBase('/api', path, {}, true)).resolves.toEqual({ ok: true })
      expect(fetchMock.mock.calls.map((call) => String(call[0]))).toEqual([
        `/api${path}`,
        '/api/auth/refresh',
        `/api${path}`,
      ])
    },
  )

  it.each(['/auth/login', '/auth/refresh'])('does not refresh on a 401 from %s', async (path) => {
    vi.spyOn(accessToken, 'getAccessToken').mockReturnValue(null)
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    const fetchMock = vi.fn().mockResolvedValue(json({ detail: 'Неверный логин или пароль' }, 401))
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetchAtBase('/api', path, {}, true)).rejects.toMatchObject({
      status: 401,
      message: 'Неверный логин или пароль',
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('apiFetchAtBase rejects unsafe bases', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it.each(['//evil/api', 'https://evil.example/api', 'javascript:alert(1)', '/\\evil/api', 'api']) (
    'refuses to send a request or bearer token to %s',
    async (base) => {
      vi.spyOn(accessToken, 'getAccessToken').mockReturnValue('secret-jwt')
      vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
      const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }))
      vi.stubGlobal('fetch', fetchMock)

      await expect(apiFetchAtBase(base, '/tasks/1', {}, true)).rejects.toMatchObject({
        status: 0,
      })
      expect(fetchMock).not.toHaveBeenCalled()
    },
  )
})

describe('apiFetchResponse', () => {
  beforeEach(() => {
    accessToken.setAccessToken('old-jwt')
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
  })

  afterEach(() => {
    accessToken.clearAccessToken()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('returns the successful response unread, with its headers', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('client-config', {
          status: 200,
          headers: { 'Content-Disposition': 'attachment; filename="a.ovpn"' },
        }),
      ),
    )

    const response = await apiFetchResponse('/configs/1/download?path=a.ovpn')

    expect(response.headers.get('Content-Disposition')).toBe('attachment; filename="a.ovpn"')
    await expect(response.text()).resolves.toBe('client-config')
  })

  it('renews the session once on 401 and retries with the new token', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('{"detail":"Неверный токен авторизации"}', { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: 'new-jwt' }), { status: 200 }))
      .mockResolvedValueOnce(new Response('backup-bytes', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const response = await apiFetchResponse('/backups/a.tar.gz/download')

    await expect(response.text()).resolves.toBe('backup-bytes')
    expect(fetchMock.mock.calls.map((call) => String(call[0]))).toEqual([
      '/api/backups/a.tar.gz/download',
      '/api/auth/refresh',
      '/api/backups/a.tar.gz/download',
    ])
    expect(new Headers(fetchMock.mock.calls[2][1].headers).get('Authorization')).toBe('Bearer new-jwt')
  })

  it('gives up after one retry', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('{"detail":"Неверный токен авторизации"}', { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: 'new-jwt' }), { status: 200 }))
      .mockResolvedValueOnce(new Response('{"detail":"Неверный токен авторизации"}', { status: 401 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetchResponse('/logs/action-logs/export')).rejects.toMatchObject({ status: 401 })
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

})

describe('node scope during session renewal', () => {
  afterEach(() => {
    setChoosesOwnNode(false)
    setExpectedNodeId(null)
    accessToken.clearAccessToken()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each([
    { own: true, node: 1, explicit: undefined, work: '1', expected: null },
    { own: false, node: 1, explicit: undefined, work: null, expected: '1' },
    { own: true, node: 1, explicit: '8', work: '8', expected: null },
    { own: true, node: 1, explicit: '', work: '', expected: null },
    { own: true, node: null, explicit: undefined, work: null, expected: null },
  ])('keeps work=$work expected=$expected after 401', async ({ own, node, explicit, work, expected }) => {
    setChoosesOwnNode(own)
    setExpectedNodeId(node)
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue(null)
    const sent: Headers[] = []
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      if (url.endsWith('/auth/refresh')) {
        setExpectedNodeId(2)
        if (explicit !== undefined) setChoosesOwnNode(false)
        return Response.json({ access_token: 'renewed' })
      }
      sent.push(new Headers(init.headers))
      return Response.json({}, { status: sent.length === 1 ? 401 : 200 })
    })
    await apiFetch('/dns-servers', {
      method: 'PUT',
      headers: explicit === undefined ? undefined : { 'X-Work-Node-Id': explicit },
    })
    expect(sent.map((h) => [h.get('X-Work-Node-Id'), h.get('X-Expected-Node-Id')]))
      .toEqual([[work, expected], [work, expected]])
    expect(sent[1].get('Authorization')).toBe('Bearer renewed')
  })
})

describe('чтение, когда активный узел сменили в другом месте', () => {
  afterEach(() => {
    setExpectedNodeId(null)
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('ждёт выбора узла и повторяется один раз, запись отклоняется сразу', async () => {
    const changed = () =>
      new Response(JSON.stringify({ detail: { code: 'active_node_changed', message: 'сменился' } }), { status: 409 })
    const fetchMock = vi.fn(async () => changed())
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue('')
    const tracker = createActiveNodeTracker()
    tracker.show(1)

    await expect(apiFetch('/edit-files/a', { method: 'PUT' })).rejects.toMatchObject({ status: 409 })
    const settled = vi.fn()
    const first = apiFetch('/edit-files/a')
    const second = apiFetch('/edit-files/a')
    void first.finally(settled)
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    await new Promise((resolve) => setTimeout(resolve))
    expect(settled).not.toHaveBeenCalled()

    fetchMock.mockImplementation(async () => new Response(JSON.stringify({ content: 'node 1' })))
    tracker.show(1)

    await expect(Promise.all([first, second])).resolves.toEqual([{ content: 'node 1' }, { content: 'node 1' }])
    expect(fetchMock).toHaveBeenCalledTimes(4)
    const sent = new Headers((fetchMock.mock.calls as unknown as [string, RequestInit][])[3][1].headers)
    expect(sent.get('X-Expected-Node-Id')).toBe('1')
  })

  it('пропавший узел вкладки: чтение ждёт новый узел, а сам запрос об узле не ждёт', async () => {
    const lost = () =>
      new Response(JSON.stringify({ detail: { code: 'work_node_unavailable', message: 'нет узла' } }), { status: 409 })
    const fetchMock = vi.fn(async () => lost())
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(webSession, 'getWebSessionId').mockReturnValue('')
    const conflict = vi.fn()
    const off = onActiveNodeChanged(conflict)
    const tracker = createActiveNodeTracker()
    tracker.show(2)

    await expect(getActiveNode()).rejects.toMatchObject({ status: 409 })
    expect(conflict).not.toHaveBeenCalled()

    const read = apiFetch('/edit-files/a')
    await vi.waitFor(() => expect(conflict).toHaveBeenCalledTimes(1))
    fetchMock.mockImplementation(async () => new Response(JSON.stringify({ content: 'main' })))
    tracker.show(1)

    await expect(read).resolves.toEqual({ content: 'main' })
    off()
  })
})
