// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { dismissPublicPortalBanner, fetchPublicPortalMeta, redeemPublicPortalCode } from './portal'

const meta = {
  token: 't',
  title: 'Portal',
}

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn())
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('public portal fetch', () => {
  it('replaces a network failure with a Russian unreachable message', async () => {
    vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(fetchPublicPortalMeta('t')).rejects.toThrow(/Не удалось связаться с сервером/)
    await expect(redeemPublicPortalCode('t', '123456')).rejects.toThrow(
      /Не удалось связаться с сервером/,
    )
    await expect(dismissPublicPortalBanner('t')).rejects.toThrow(/Не удалось связаться с сервером/)
  })

  it('falls back to a Russian message for a non-JSON error response', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response('<!doctype html><html>502</html>', { status: 502 }),
    )

    await expect(fetchPublicPortalMeta('t')).rejects.toThrow('Не удалось загрузить страницу')
    await expect(redeemPublicPortalCode('t', '1')).rejects.toThrow('Не удалось активировать ключ')
  })

  it('keeps the server detail when it is a string', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Ссылка недействительна' }), { status: 404 }),
    )

    await expect(fetchPublicPortalMeta('t')).rejects.toThrow('Ссылка недействительна')
  })

  it('parses a successful response', async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify(meta), { status: 200 }))

    await expect(fetchPublicPortalMeta('t')).resolves.toEqual(meta)
  })
})
