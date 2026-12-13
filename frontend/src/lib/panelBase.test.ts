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
