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

    await expect(fetchPublicPortalMeta('t')).rejects.toBeInstanceOf(Error)
    await expect(redeemPublicPortalCode('t', '123456')).rejects.toBeInstanceOf(Error)
    await expect(dismissPublicPortalBanner('t')).rejects.toBeInstanceOf(Error)
  })

  it('falls back to a Russian message for a non-JSON error response', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response('<!doctype html><html>502</html>', { status: 502 }),
    )

    const metaError = await fetchPublicPortalMeta('t').catch((err: unknown) => err)
    expect(metaError).toBeInstanceOf(Error)
    expect((metaError as Error).message).not.toContain('<html')
    await expect(redeemPublicPortalCode('t', '1')).rejects.toBeInstanceOf(Error)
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
