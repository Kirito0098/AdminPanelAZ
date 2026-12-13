// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { lazy } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LazyPage, { PageLoadingFallback } from './LazyPage'

const NeverReady = lazy(() => new Promise<{ default: () => null }>(() => {}))

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('LazyPage', () => {
  it('рисует каркас страницы, а после долгой загрузки предлагает «Повторить»', () => {
    render(
      <MemoryRouter>
        <LazyPage>
          <NeverReady />
        </LazyPage>
      </MemoryRouter>,
    )

    expect(screen.getByLabelText('Загрузка страницы')).toBeTruthy()
    expect(screen.queryByText('Повторить')).toBeNull()

    act(() => {
      vi.advanceTimersByTime(8_000)
    })

    expect(screen.getByText('Повторить')).toBeTruthy()
  })

  it('«Повторить» сбрасывает ожидание и запускает повтор', () => {
    const onRetry = vi.fn()
    render(<PageLoadingFallback onRetry={onRetry} />)

    act(() => {
      vi.advanceTimersByTime(8_000)
    })
    fireEvent.click(screen.getByText('Повторить'))

    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText('Загрузка страницы')).toBeTruthy()
    expect(screen.queryByText('Повторить')).toBeNull()
  })
})
