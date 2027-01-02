import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SERVER_UNREACHABLE_MESSAGE } from '@/api/http'

const initData = vi.hoisted(() => ({ value: 'init-data' as string | null }))

vi.mock('@/tg-mini/lib/telegramInitData', () => ({
  getTelegramWebApp: () => ({}),
  resolveTelegramInitData: () => initData.value,
  waitForTelegramInitData: async () => initData.value,
}))

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function authHeader(call: unknown[]): string | null {
  return new Headers((call[1] as RequestInit | undefined)?.headers).get('Authorization')
}

async function loadApi() {
  vi.resetModules()
  return import('./api')
}

/** Реальный путь входа: токен выставляется только через refreshTgSessionFromInitData. */
async function signIn(api: Awaited<ReturnType<typeof loadApi>>, token = 'old') {
  vi.stubGlobal('fetch', vi.fn(async () => json(200, { access_token: token })))
  await api.refreshTgSessionFromInitData('init-data')
}

describe('Mini App plan configs', () => {
  let api: Awaited<ReturnType<typeof loadApi>>

  beforeEach(async () => {
    initData.value = 'init-data'
    api = await loadApi()
    await signIn(api)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('preserves the auth reason without granting or refreshing a session', async () => {
    const fetchMock = vi.fn(async () => json(401, { detail: { code: 'tg_unlinked' } }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.refreshTgSessionFromInitData('init-data')).rejects.toMatchObject({
      status: 401, payload: { code: 'tg_unlinked' },
    })
    expect(api.getTgToken()).toBeFalsy()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('adds and deletes plan names via the panel /api/me/plan-configs route', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => json(200, { index: 2, task_id: 'task-1' }))
    vi.stubGlobal('fetch', fetchMock)

    await api.createTgMePlanConfig()
    await api.deleteTgMePlanConfig(2, true)

    const [addUrl, addInit] = fetchMock.mock.calls[0]
    expect(String(addUrl)).toContain('/api/me/plan-configs')
    expect(addInit?.method).toBe('POST')
    expect(String(addUrl)).not.toContain('/tg-mini/')

    const [delUrl, delInit] = fetchMock.mock.calls[1]
    expect(String(delUrl)).toBe('/api/me/plan-configs/2?confirm_deletions=true')
    expect(delInit?.method).toBe('DELETE')
  })
})

describe('Mini App token storage', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('keeps the token in memory and drops the legacy localStorage copy', async () => {
    const storage = { getItem: vi.fn(() => 'legacy'), setItem: vi.fn(), removeItem: vi.fn() }
    vi.stubGlobal('localStorage', storage)

    const api = await loadApi()
    expect(storage.removeItem).toHaveBeenCalledWith('tg_token')
    expect(api.getTgToken()).toBeNull()

    await signIn(api, 't1')
    expect(api.getTgToken()).toBe('t1')
    api.clearTgToken()
    expect(api.getTgToken()).toBeNull()
    expect(storage.setItem).not.toHaveBeenCalled()
    expect(storage.getItem).not.toHaveBeenCalled()
  })
})

describe('Mini App session refresh', () => {
  let api: Awaited<ReturnType<typeof loadApi>>

  beforeEach(async () => {
    initData.value = 'init-data'
    api = await loadApi()
    await signIn(api)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('clears the token when Telegram gives no initData to renew with', async () => {
    initData.value = null
    const fetchMock = vi.fn(async () => json(401, { detail: 'expired' }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(api.getTgConfigs()).rejects.toMatchObject({ status: 401 })
    expect(api.getTgToken()).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('renews the token once for parallel 401s and retries each request', async () => {
    let releaseAuth!: () => void
    const authGate = new Promise<void>((resolve) => {
      releaseAuth = resolve
    })
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/tg-mini/auth')) {
        await authGate
        return json(200, { access_token: 'new' })
      }
      const auth = new Headers(init?.headers).get('Authorization')
      return auth === 'Bearer new' ? json(200, { ok: url }) : json(401, { detail: 'expired' })
    })
    vi.stubGlobal('fetch', fetchMock)

    const pending = Promise.all([
      api.getTgConfigs(),
      api.getTgConfigs(),
      (await import('@/api/settings')).getFeatureModules(),
    ])
    await vi.waitFor(() => expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/auth'))).toHaveLength(1))
    releaseAuth()
    const results = await pending

    expect(results).toHaveLength(3)
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/tg-mini/auth'))).toHaveLength(1)
    expect(api.getTgToken()).toBe('new')
  })

  it('does not drop the old token while the renewal is in flight', async () => {
    let releaseAuth!: () => void
    const authGate = new Promise<void>((resolve) => {
      releaseAuth = resolve
    })
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/tg-mini/auth')) {
        await authGate
        return json(200, { access_token: 'new' })
      }
      const auth = new Headers(init?.headers).get('Authorization')
      return auth === 'Bearer new' ? json(200, { ok: true }) : json(401, { detail: 'expired' })
    })
    vi.stubGlobal('fetch', fetchMock)

    const pending = api.getTgConfigs()
    await vi.waitFor(() =>
      expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/tg-mini/auth'))).toHaveLength(1),
    )
    expect(api.getTgToken()).toBe('old')
    releaseAuth()
    await expect(pending).resolves.toEqual({ ok: true })
    expect(api.getTgToken()).toBe('new')
  })

  it('retries without a new /auth when another request already renewed the token', async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/tg-mini/auth')) return json(200, { access_token: 'renewed' })
      const auth = new Headers(init?.headers).get('Authorization')
      if (auth === 'Bearer old') {
        // Другой запрос обновил токен, пока этот ждал ответа.
        await api.refreshTgSessionFromInitData('init-data')
        return json(401, { detail: 'expired' })
      }
      return json(200, { ok: true })
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(api.getTgConfigs()).resolves.toEqual({ ok: true })

    const configCalls = fetchMock.mock.calls.filter((c) => !String(c[0]).endsWith('/tg-mini/auth'))
    expect(configCalls.map(authHeader)).toEqual(['Bearer old', 'Bearer renewed'])
  })

  it('clears the token when the renewal is refused', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        url.endsWith('/tg-mini/auth')
          ? json(401, { detail: 'TG ID не привязан' })
          : json(401, { detail: 'expired' }),
      ),
    )

    await expect(api.getTgConfigs()).rejects.toMatchObject({ status: 401 })
    expect(api.getTgToken()).toBeNull()
  })
})

describe('Mini App active node scope', () => {
  let api: Awaited<ReturnType<typeof loadApi>>

  beforeEach(async () => {
    initData.value = 'init-data'
    api = await loadApi()
    await signIn(api)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  function nodeHeader(call: unknown[]): string | null {
    return new Headers((call[1] as RequestInit | undefined)?.headers).get('X-Expected-Node-Id')
  }

  it('marks node-scoped writes with the active node it shows, and only writes', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      String(url).endsWith('/tg-mini/nodes')
        ? json(200, { active_node_id: 7, nodes: [] })
        : json(200, { message: 'ok' }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const { updateConfig } = await import('@/api/configs')
    const { openvpnTempBlock } = await import('@/api/vpnAccess')

    await api.getTgNodes()
    await updateConfig(5, { description: 'x' })
    await openvpnTempBlock('ivan', 3)
    await api.getTgConfigs()

    expect(nodeHeader(fetchMock.mock.calls[0])).toBeNull()
    expect(nodeHeader(fetchMock.mock.calls[1])).toBe('7')
    expect(nodeHeader(fetchMock.mock.calls[2])).toBe('7')
    expect(nodeHeader(fetchMock.mock.calls[3])).toBeNull()
  })

  it('lets a page name the node it shows and clear it again', async () => {
    const fetchMock = vi.fn(async () => json(200, { message: 'ok' }))
    vi.stubGlobal('fetch', fetchMock)
    const { updateConfig } = await import('@/api/configs')

    api.setTgExpectedNodeId(3)
    await updateConfig(5, { description: 'x' })
    api.setTgExpectedNodeId(null)
    await updateConfig(5, { description: 'x' })

    expect(nodeHeader(fetchMock.mock.calls[0])).toBe('3')
    expect(nodeHeader(fetchMock.mock.calls[1])).toBeNull()
  })

  it('adopts the node it activated itself', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      String(url).endsWith('/tg-mini/nodes/2/activate')
        ? json(200, { node: { id: 2 }, health: {} })
        : json(200, { message: 'ok' }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const { updateConfig } = await import('@/api/configs')

    await api.activateTgNode(2)
    await updateConfig(5, { description: 'x' })

    expect(nodeHeader(fetchMock.mock.calls[1])).toBe('2')
  })

  it('shows the server text when the active node changed and asks pages to reload', async () => {
    const { onActiveNodeChanged } = await import('@/lib/expectedNode')
    const listener = vi.fn()
    const off = onActiveNodeChanged(listener)
    const serverMessage = 'Активный узел сменился на «B» — действие не выполнено'
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        json(409, {
          detail: {
            code: 'active_node_changed',
            active_node_id: 9,
            message: serverMessage,
          },
        }),
      ),
    )
    const { updateConfig } = await import('@/api/configs')

    await expect(updateConfig(5, { description: 'x' })).rejects.toMatchObject({
      status: 409,
      message: serverMessage,
    })
    expect(listener).toHaveBeenCalledTimes(1)
    off()
  })

  it('keeps unrelated 409s to itself', async () => {
    const { onActiveNodeChanged } = await import('@/lib/expectedNode')
    const listener = vi.fn()
    const off = onActiveNodeChanged(listener)
    vi.stubGlobal('fetch', vi.fn(async () => json(409, { code: 'access_until_conflict' })))
    const { updateConfig } = await import('@/api/configs')

    await expect(updateConfig(5, { description: 'x' })).rejects.toMatchObject({ status: 409 })
    expect(listener).not.toHaveBeenCalled()
    off()
  })
})

describe('Mini App owner config actions', () => {
  let api: Awaited<ReturnType<typeof loadApi>>

  beforeEach(async () => {
    initData.value = 'init-data'
    api = await loadApi()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('reads files through the owning node (/me), not the active node', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => json(200, { files: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await api.getTgConfigFiles(132)

    expect(String(fetchMock.mock.calls[0][0])).toContain('/tg-mini/me/configs/132/files')
  })

  it('sends the file through the owning node (/me)', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      json(200, { message: 'ok' }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await api.sendTgConfig(132, { path: '/root/profile.ovpn', destination: 'self' })

    expect(String(fetchMock.mock.calls[0][0])).toContain('/tg-mini/me/configs/132/send')
  })
})

describe('Mini App network failures', () => {
  let api: Awaited<ReturnType<typeof loadApi>>

  beforeEach(async () => {
    initData.value = 'init-data'
    api = await loadApi()
    await signIn(api)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('turns an unreachable server into status 0 with the shared unreachable message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch')
      }),
    )

    await expect(api.getTgConfigs()).rejects.toMatchObject({
      status: 0,
      message: SERVER_UNREACHABLE_MESSAGE,
    })
  })
})
