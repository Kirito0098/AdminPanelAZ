// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AutoRefreshControl from './AutoRefreshControl'

let neighbourRenders = 0
function Neighbour() {
  neighbourRenders += 1
  return <div>neighbor</div>
}

beforeEach(() => {
  vi.useFakeTimers()
  neighbourRenders = 0
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('AutoRefreshControl', () => {
  it('тик меняет только текст внутри контрола', async () => {
    render(
      <>
        <AutoRefreshControl
          enabled
          onToggle={() => {}}
          intervalSec={3}
          refreshing={false}
          onManualRefresh={() => {}}
        />
        <Neighbour />
      </>,
    )
    expect(neighbourRenders).toBe(1)

    await vi.advanceTimersByTimeAsync(1000)
    expect(screen.getByText('2с')).toBeTruthy()
    expect(neighbourRenders).toBe(1)

    await vi.advanceTimersByTimeAsync(1000)
    expect(screen.getByText('1с')).toBeTruthy()
    expect(neighbourRenders).toBe(1)
  })

  it('на нуле вызывает onAutoRefresh и сбрасывает отсчёт', async () => {
    const onAutoRefresh = vi.fn()
    render(
      <AutoRefreshControl
        enabled
        onToggle={() => {}}
        intervalSec={2}
        refreshing={false}
        onManualRefresh={() => {}}
        onAutoRefresh={onAutoRefresh}
      />,
    )

    await vi.advanceTimersByTimeAsync(2000)
    expect(onAutoRefresh).toHaveBeenCalledTimes(1)
    expect(screen.getByText('2с')).toBeTruthy()
  })

  it('resetKey сбрасывает отсчёт', async () => {
    const props = {
      enabled: true,
      onToggle: () => {},
      intervalSec: 5,
      refreshing: false,
      onManualRefresh: () => {},
    }
    const { rerender } = render(<AutoRefreshControl {...props} resetKey="a" />)
    await vi.advanceTimersByTimeAsync(4000)
    expect(screen.getByText('1с')).toBeTruthy()

    rerender(<AutoRefreshControl {...props} resetKey="b" />)
    expect(screen.getByText('5с')).toBeTruthy()
  })

  it('устаревший countdown показывается как есть', () => {
    render(
      <AutoRefreshControl
        enabled
        onToggle={() => {}}
        intervalSec={10}
        refreshing={false}
        onManualRefresh={() => {}}
        countdown={7}
      />,
    )
    expect(screen.getByText('7с')).toBeTruthy()
  })
})
