// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NotificationProvider, useNotifications } from './NotificationContext'

type NotificationsApi = ReturnType<typeof useNotifications>

let api: NotificationsApi

function Grab() {
  api = useNotifications()
  return null
}

function renderProvider() {
  return render(
    <NotificationProvider>
      <Grab />
    </NotificationProvider>,
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('NotificationContext: стек и таймеры тостов', () => {
  it('держит не больше 4 тостов и отменяет таймер вытесненного', () => {
    renderProvider()

    act(() => {
      for (let i = 1; i <= 6; i += 1) api.success(`toast-${i}`)
    })

    expect(document.querySelectorAll('[data-toast-id]')).toHaveLength(4)
    expect(screen.queryByText('toast-1')).toBeNull()
    expect(screen.queryByText('toast-2')).toBeNull()
    expect(screen.getByText('toast-3')).toBeTruthy()
    expect(screen.getByText('toast-6')).toBeTruthy()
    expect(vi.getTimerCount()).toBe(4)
  })

  it('ошибка живёт дольше успеха (10 секунд против 4,5)', () => {
    renderProvider()

    act(() => api.error('boom'))
    act(() => vi.advanceTimersByTime(5000))
    expect(screen.getByText('boom')).toBeTruthy()

    act(() => vi.advanceTimersByTime(5000))
    expect(screen.queryByText('boom')).toBeNull()
  })

  it('предупреждение живёт 7 секунд', () => {
    renderProvider()

    act(() => api.warning('warn'))
    act(() => vi.advanceTimersByTime(6900))
    expect(screen.getByText('warn')).toBeTruthy()

    act(() => vi.advanceTimersByTime(100))
    expect(screen.queryByText('warn')).toBeNull()
  })

  it('пауза на наведении останавливает таймер и возобновляет остаток', () => {
    renderProvider()

    act(() => api.success('hold'))
    const wrapper = screen.getByText('hold').closest('[data-toast-id]')
    expect(wrapper).not.toBeNull()
    act(() => vi.advanceTimersByTime(3000))

    fireEvent.mouseEnter(wrapper as Element)
    act(() => vi.advanceTimersByTime(5000))
    expect(screen.getByText('hold')).toBeTruthy()

    fireEvent.mouseLeave(wrapper as Element)
    act(() => vi.advanceTimersByTime(1500))
    expect(screen.queryByText('hold')).toBeNull()
  })

  it('пауза на фокусе останавливает таймер', () => {
    renderProvider()

    act(() => api.notify('info', 'focus-hold', 1000))
    const wrapper = screen.getByText('focus-hold').closest('[data-toast-id]') as Element

    fireEvent.focus(wrapper)
    act(() => vi.advanceTimersByTime(5000))
    expect(screen.getByText('focus-hold')).toBeTruthy()

    fireEvent.blur(wrapper)
    act(() => vi.advanceTimersByTime(1000))
    expect(screen.queryByText('focus-hold')).toBeNull()
  })

  it('дедуплицирует одинаковые сообщения в окне 5 секунд', () => {
    renderProvider()

    act(() => {
      api.success('same')
      api.success('same')
    })

    expect(document.querySelectorAll('[data-toast-id]')).toHaveLength(1)
  })

  it('чистит таймеры при размонтировании и не содержит aria-live на контейнере', () => {
    const view = renderProvider()

    act(() => api.success('cleanup'))
    expect(document.querySelector('[aria-live="polite"]')).toBeNull()
    expect(vi.getTimerCount()).toBe(1)

    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
