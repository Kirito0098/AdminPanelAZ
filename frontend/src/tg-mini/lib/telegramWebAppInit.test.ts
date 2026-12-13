// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

type Listener = () => void

function fakeWebApp() {
  const listeners = new Map<string, Listener[]>()
  return {
    ready: vi.fn(),
    expand: vi.fn(),
    initData: '',
    initDataUnsafe: {},
    themeParams: {},
    colorScheme: 'dark' as const,
    onEvent: vi.fn((event: string, cb: Listener) => {
      listeners.set(event, [...(listeners.get(event) ?? []), cb])
    }),
    offEvent: vi.fn((event: string, cb: Listener) => {
      listeners.set(event, (listeners.get(event) ?? []).filter((item) => item !== cb))
    }),
    listeners,
  }
}

function setWebApp(tg: unknown) {
  Object.defineProperty(window, 'Telegram', { configurable: true, value: { WebApp: tg } })
}

afterEach(() => {
  vi.resetModules()
  setWebApp(undefined)
})

describe('initTelegramWebApp', () => {
  it('keeps exactly one subscription per event after repeated initialisation', async () => {
    const tg = fakeWebApp()
    setWebApp(tg)
    const { initTelegramWebApp } = await import('@/tg-mini/lib/telegramWebAppInit')

    initTelegramWebApp()
    initTelegramWebApp()

    expect(tg.onEvent).toHaveBeenCalledTimes(2)
    expect(tg.listeners.get('themeChanged')).toHaveLength(1)
    expect(tg.listeners.get('viewportChanged')).toHaveLength(1)
    expect(tg.ready).toHaveBeenCalledTimes(2)
  })

  it('moves the handlers when Telegram hands over a new WebApp object', async () => {
    const first = fakeWebApp()
    setWebApp(first)
    const { initTelegramWebApp } = await import('@/tg-mini/lib/telegramWebAppInit')
    initTelegramWebApp()

    const second = fakeWebApp()
    setWebApp(second)
    initTelegramWebApp()

    expect(first.offEvent).toHaveBeenCalledWith('themeChanged', expect.any(Function))
    expect(first.listeners.get('themeChanged')).toHaveLength(0)
    expect(second.listeners.get('themeChanged')).toHaveLength(1)
  })
})
