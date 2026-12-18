// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

async function loadPanelBase(accessPath: string | undefined) {
  vi.resetModules()
  window.__PANEL_ACCESS_PATH__ = accessPath
  return import('./panelBase')
}

afterEach(() => {
  window.__PANEL_ACCESS_PATH__ = undefined
})

describe('panelBase access path validation', () => {
  it('нормализует корректный ACCESS_PATH как backend', async () => {
    const { normalizeAccessPathInput, apiBaseForAccessPath } = await loadPanelBase(undefined)

    expect(normalizeAccessPathInput(' panel/ ')).toBe('/panel')
    expect(normalizeAccessPathInput('/panel/')).toBe('/panel')
    expect(normalizeAccessPathInput('/panel/sub_1')).toBe('/panel/sub_1')
    expect(normalizeAccessPathInput('/')).toBe('')
    expect(apiBaseForAccessPath('/panel')).toBe('/panel/api')
    expect(apiBaseForAccessPath('')).toBe('/api')
  })

  it.each([
    '//evil',
    '//evil.example',
    'https://evil.example',
    'javascript:alert(1)',
    '/panel//sub',
    '/panel/../sub',
    '/a.b',
    '/a?b',
    '/a#b',
    '/api',
    '/assets',
    '/metrics',
    '/p',
    '/p/abc',
    '/панель',
  ])('отклоняет небезопасный ACCESS_PATH %s', async (raw) => {
    const { normalizeAccessPathInput, apiBaseForAccessPath } = await loadPanelBase(undefined)

    expect(normalizeAccessPathInput(raw)).toBe('')
    expect(apiBaseForAccessPath(raw)).toBe('/api')
  })

  it('не строит protocol-relative API-базу из внедрённого пути', async () => {
    const { apiBase, routerBasename } = await loadPanelBase('//evil')

    expect(apiBase).toBe('/api')
    expect(routerBasename).toBeUndefined()
  })
})

describe('panelBase.publicApiUrl', () => {
  it('учитывает ACCESS_PATH панели', async () => {
    const { publicApiUrl } = await loadPanelBase('/panel')

    expect(publicApiUrl('/auth/telegram')).toBe(`${window.location.origin}/panel/api/auth/telegram`)
  })

  it('без ACCESS_PATH отдаёт /api', async () => {
    const { publicApiUrl } = await loadPanelBase(undefined)

    expect(publicApiUrl('/auth/captcha')).toBe(`${window.location.origin}/api/auth/captcha`)
  })
})
