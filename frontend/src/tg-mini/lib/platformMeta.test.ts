// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { guessInstallPlatform } from '@/tg-mini/lib/platformMeta'

const MAC_UA =
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15'
const WINDOWS_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36'

function setTelegramPlatform(platform: string | undefined) {
  Object.defineProperty(window, 'Telegram', {
    configurable: true,
    value: platform ? { WebApp: { platform } } : undefined,
  })
}

afterEach(() => {
  setTelegramPlatform(undefined)
})

describe('guessInstallPlatform', () => {
  it('does not assume Windows for Telegram Desktop on macOS', () => {
    setTelegramPlatform('tdesktop')
    expect(guessInstallPlatform(MAC_UA)).toBe('mac')
  })

  it('recognises Windows and Linux desktops', () => {
    setTelegramPlatform('tdesktop')
    expect(guessInstallPlatform(WINDOWS_UA)).toBe('windows')
    expect(guessInstallPlatform('Mozilla/5.0 (X11; Linux x86_64) Firefox/121.0')).toBe('linux')
  })

  it('falls back to a neutral default, not Windows, when the user agent says nothing', () => {
    setTelegramPlatform('web')
    expect(guessInstallPlatform('')).not.toBe('windows')
  })

  it('keeps the mobile platforms Telegram reports', () => {
    setTelegramPlatform('ios')
    expect(guessInstallPlatform(MAC_UA)).toBe('ios')
    setTelegramPlatform('android')
    expect(guessInstallPlatform(WINDOWS_UA)).toBe('android')
  })
})
