import { afterEach, describe, expect, it, vi } from 'vitest'
import type { WireGuardPeer } from '@/types'
import { isWireGuardOnline } from './wireguardStatus'

const peer = (handshake: string | null): WireGuardPeer =>
  ({ latest_handshake: handshake }) as WireGuardPeer

describe('isWireGuardOnline', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('treats a missing handshake as offline', () => {
    expect(isWireGuardOnline(peer(null))).toBe(false)
    expect(isWireGuardOnline(peer(''))).toBe(false)
  })

  it('uses the 180 second threshold on naive UTC timestamps', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-13T12:00:00Z'))

    expect(isWireGuardOnline(peer('2026-12-13T11:57:01'))).toBe(true)
    expect(isWireGuardOnline(peer('2026-12-13T11:56:59'))).toBe(false)
  })

  it('rejects a future handshake and a broken timestamp', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-13T12:00:00Z'))

    expect(isWireGuardOnline(peer('2026-12-13T12:03:00'))).toBe(false)
    expect(isWireGuardOnline(peer('not-a-date'))).toBe(false)
  })

  it('interprets a zone-less server timestamp as UTC, not browser-local', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-13T12:00:00Z'))

    expect(isWireGuardOnline(peer('2026-12-13T11:58:00'))).toBe(true)
    expect(isWireGuardOnline(peer('2026-12-13T12:05:00+03:00'))).toBe(false)
  })
})
