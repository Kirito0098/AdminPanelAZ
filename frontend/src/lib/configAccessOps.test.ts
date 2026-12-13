// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { copyConfigPortalLink } from './configAccessOps'

const portal = vi.hoisted(() => ({
  createPortalLink: vi.fn(async () => ({ url: 'https://portal.example.com/p/token' })),
  rotatePortalLink: vi.fn(async () => ({ url: 'https://portal.example.com/p/new' })),
  revokePortalLink: vi.fn(async () => {}),
}))

vi.mock('@/api/portal', () => portal)

afterEach(() => {
  Reflect.deleteProperty(navigator, 'clipboard')
  vi.clearAllMocks()
})

describe('copyConfigPortalLink', () => {
  it('returns the created link even when the clipboard is unavailable', async () => {
    Object.defineProperty(document, 'execCommand', { configurable: true, value: () => false })
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })

    await expect(copyConfigPortalLink('ivan')).resolves.toEqual({
      url: 'https://portal.example.com/p/token',
      copied: false,
    })
    Reflect.deleteProperty(document, 'execCommand')
    Reflect.deleteProperty(window, 'isSecureContext')
  })

  it('reports copied when the clipboard accepts the link', async () => {
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true })
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn(async () => {}) },
    })

    await expect(copyConfigPortalLink('ivan')).resolves.toEqual({
      url: 'https://portal.example.com/p/token',
      copied: true,
    })
  })
})
