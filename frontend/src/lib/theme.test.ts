// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyThemeClass, bootstrapMiniAppTheme, getStoredTheme } from './theme'

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  document.documentElement.className = ''
})

describe('theme: запрещённый localStorage', () => {
  it('bootstrapMiniAppTheme не бросает и применяет тёмную тему', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })

    expect(() => bootstrapMiniAppTheme()).not.toThrow()
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(getStoredTheme()).toBe('dark')
  })

  it('applyThemeClass не бросает на ошибке записи', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })

    expect(() => applyThemeClass('light')).not.toThrow()
    expect(document.documentElement.classList.contains('dark')).toBe(false)
  })

  it('сохранённая светлая тема применяется', () => {
    localStorage.setItem('theme', 'light')

    bootstrapMiniAppTheme()

    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(getStoredTheme()).toBe('light')
  })
})
