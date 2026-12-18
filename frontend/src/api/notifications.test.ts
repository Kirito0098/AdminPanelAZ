// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { openNotificationsStream } from './notifications'

class FakeEventSource {
  static instances: FakeEventSource[] = []
  url: string
  closed = false
  private listeners = new Map<string, ((event: Event) => void)[]>()

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  addEventListener(type: string, listener: (event: Event) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener])
  }

  close() {
    this.closed = true
  }

  emit(type: string, event: Event) {
    for (const listener of this.listeners.get(type) ?? []) listener(event)
  }
}

function ticketFetch() {
  return vi.fn(
    async () =>
      new Response(JSON.stringify({ ticket: 't1', expires_in_seconds: 30 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
  )
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
  vi.stubGlobal('fetch', ticketFetch())
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('openNotificationsStream', () => {
  it('пропускает битый кадр и не роняет поток', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const onUpdate = vi.fn()
    const handle = openNotificationsStream(onUpdate)

    await vi.waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
    const source = FakeEventSource.instances[0]

    source.emit('update', new MessageEvent('update', { data: '{"broken' }))
    source.emit('update', new MessageEvent('update', { data: '{"ok":1}' }))

    expect(onUpdate).toHaveBeenCalledTimes(1)
    expect(onUpdate).toHaveBeenCalledWith({ ok: 1 })
    expect(consoleError).toHaveBeenCalledTimes(1)

    handle.close()
  })

  it('сообщает об ошибке серверного события error и зовёт onOpen при открытии', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const onError = vi.fn()
    const onOpen = vi.fn()
    const handle = openNotificationsStream(vi.fn(), { onError, onOpen })

    await vi.waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
    const source = FakeEventSource.instances[0]

    source.emit('open', new Event('open'))
    source.emit('error', new MessageEvent('error', { data: '{"detail":"db fail"}' }))

    expect(onOpen).toHaveBeenCalledTimes(1)
    expect(onError).toHaveBeenCalledTimes(1)
    expect(typeof onError.mock.calls[0][0]).toBe('string')
    expect(consoleError).toHaveBeenCalledTimes(1)

    handle.close()
  })

  it('сообщает об обрыве соединения и планирует переподключение', async () => {
    const onError = vi.fn()
    const handle = openNotificationsStream(vi.fn(), { onError })

    await vi.waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
    FakeEventSource.instances[0].emit('error', new Event('error'))

    expect(onError).toHaveBeenCalledTimes(1)
    expect(typeof onError.mock.calls[0][0]).toBe('string')
    expect(FakeEventSource.instances[0].closed).toBe(true)

    handle.close()
  })
})
