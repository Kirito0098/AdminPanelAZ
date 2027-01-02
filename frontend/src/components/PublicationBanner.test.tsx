// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import PublicationBanner from './PublicationBanner'

vi.mock('@/context/ProgressContext', () => ({ useBackgroundTaskState: () => ({ backgroundTaskPolling: false }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => ({ error: vi.fn(), success: vi.fn() }) }))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

const pending = { operation_id: 'current', remaining_seconds: 18, access_url: 'https://panel.test/sub/', can_confirm: true }
const request = vi.fn<typeof fetch>()

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', request)
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  request.mockReset()
})

it.each(['confirm', 'cancel'] as const)('only sends an explicit %s for the pending operation', async action => {
  request.mockResolvedValueOnce(Response.json({ ...pending, can_confirm: action === 'confirm' }))
    .mockResolvedValueOnce(Response.json({ message: 'ok' }))
    .mockResolvedValueOnce(Response.json(null))
  await act(async () => { render(<PublicationBanner onPendingChange={vi.fn()} />) })
  expect(screen.getByRole('link').getAttribute('href')).toBe(pending.access_url)
  expect(request).toHaveBeenCalledTimes(1)
  const buttons = screen.getAllByRole('button')
  expect(buttons).toHaveLength(action === 'confirm' ? 2 : 1)
  await act(async () => { buttons[0].click() })
  expect(request).toHaveBeenNthCalledWith(2, expect.stringMatching(new RegExp(`/publication/${action}$`)),
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ operation_id: pending.operation_id }) }))
  expect(screen.queryByRole('timer')).toBeNull()
})

it('keeps counting through restart, resyncs and expires without sending a decision', async () => {
  request.mockResolvedValueOnce(Response.json(pending))
    .mockRejectedValueOnce(new TypeError())
    .mockResolvedValueOnce(Response.json({ ...pending, remaining_seconds: 2 }))
  await act(async () => { render(<PublicationBanner onPendingChange={vi.fn()} />) })
  const seconds = () => parseInt(screen.getByRole('timer').textContent ?? '', 10)
  expect(seconds()).toBe(18)
  await act(() => vi.advanceTimersByTimeAsync(5000))
  expect(seconds()).toBe(13)
  await act(() => vi.advanceTimersByTimeAsync(5000))
  expect(seconds()).toBe(2)
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(screen.queryByRole('button')).toBeNull()
  expect(request.mock.calls.every(([, options]) => !options?.method || options.method === 'GET')).toBe(true)
})
