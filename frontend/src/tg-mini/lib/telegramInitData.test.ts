// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { resolveTelegramInitData } from './telegramInitData'

afterEach(() => {
  window.history.replaceState(null, '', '/')
})

describe('resolveTelegramInitData', () => {
  it('reads launch-hash initData', () => {
    window.history.replaceState(null, '', '/tg-mini.html#tgWebAppData=hash-secret')
    expect(resolveTelegramInitData(null)).toBe('hash-secret')
  })

  it('ignores initData supplied in the query string', () => {
    window.history.replaceState(null, '', '/tg-mini.html?tgWebAppData=search-secret')
    expect(resolveTelegramInitData(null)).toBe('')
  })

  it('prefers WebApp.initData over the hash', () => {
    window.history.replaceState(null, '', '/tg-mini.html#tgWebAppData=hash-secret')
    const tg = { initData: 'webapp-secret' } as unknown as Parameters<typeof resolveTelegramInitData>[0]
    expect(resolveTelegramInitData(tg)).toBe('webapp-secret')
  })
})
