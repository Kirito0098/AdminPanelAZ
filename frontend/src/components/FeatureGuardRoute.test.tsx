// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const modules = vi.hoisted(() => ({
  loading: true,
  isEnabled: vi.fn<() => boolean>(() => true),
  refresh: vi.fn<() => Promise<void>>(() => Promise.resolve()),
}))

vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: modules.isEnabled,
    loading: modules.loading,
    refresh: modules.refresh,
  }),
}))

import FeatureGuardRoute from './FeatureGuardRoute'

beforeEach(() => {
  vi.useFakeTimers()
  modules.loading = true
  modules.isEnabled.mockClear().mockReturnValue(true)
  modules.refresh.mockClear()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('FeatureGuardRoute', () => {
  it('рисует каркас проверки модулей и «Повторить» после таймаута', () => {
    render(
      <MemoryRouter>
        <FeatureGuardRoute feature="nodes">
          <p>контент</p>
        </FeatureGuardRoute>
      </MemoryRouter>,
    )

    expect(screen.getByLabelText('Проверка модулей')).toBeTruthy()
    expect(screen.queryByText('контент')).toBeNull()

    act(() => {
      vi.advanceTimersByTime(8_000)
    })
    fireEvent.click(screen.getByText('Повторить'))

    expect(modules.refresh).toHaveBeenCalledTimes(1)
  })

  it('показывает раздел отключённым, когда модуль выключен', () => {
    modules.loading = false
    modules.isEnabled.mockReturnValue(false)

    render(
      <MemoryRouter>
        <FeatureGuardRoute feature="nodes">
          <p>контент</p>
        </FeatureGuardRoute>
      </MemoryRouter>,
    )

    expect(screen.getByText('Раздел отключён')).toBeTruthy()
    expect(screen.queryByText('контент')).toBeNull()
  })

  it('показывает контент, когда модуль включён', () => {
    modules.loading = false

    render(
      <MemoryRouter>
        <FeatureGuardRoute feature="nodes">
          <p>контент</p>
        </FeatureGuardRoute>
      </MemoryRouter>,
    )

    expect(screen.getByText('контент')).toBeTruthy()
  })
})
