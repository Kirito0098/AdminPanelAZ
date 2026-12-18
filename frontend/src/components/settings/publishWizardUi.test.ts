import { describe, expect, it } from 'vitest'
import type { VpnNetworkSettings } from '@/types'
import {
  PUBLISH_RESTART_WAIT_NOTICE,
  guessPublishAccessUrl,
  isPublishPathMovedPollMessage,
  isPublishStartTransientError,
  isPublishTransientRestartError,
  panelDomainConflictsAzHosts,
  resolvePublishTaskErrorMessage,
} from './publishWizardUi'

const settings = (overrides: Partial<VpnNetworkSettings> = {}): VpnNetworkSettings =>
  ({ server_primary_ip: '203.0.113.5', ...overrides }) as VpnNetworkSettings

describe('guessPublishAccessUrl', () => {
  it('omits an empty HTTPS port instead of printing :0', () => {
    expect(guessPublishAccessUrl('nginx_le', 'panel.example.com', '8000', '', null)).toBe(
      'https://panel.example.com/',
    )
  })

  it('keeps a valid custom HTTPS port', () => {
    expect(guessPublishAccessUrl('nginx_selfsigned', 'panel.example.com', '8000', '8443', null)).toBe(
      'https://panel.example.com:8443/',
    )
  })

  it('omits port 443', () => {
    expect(guessPublishAccessUrl('nginx_le', 'panel.example.com', '8000', '443', null)).toBe(
      'https://panel.example.com/',
    )
  })

  it('returns undefined without a domain for nginx modes', () => {
    expect(guessPublishAccessUrl('nginx_le', ' ', '8000', '8443', null)).toBeUndefined()
  })

  it('uses the backend port for uvicorn modes and drops invalid values', () => {
    expect(guessPublishAccessUrl('uvicorn_selfsigned', 'panel.example.com', '8000', '', null)).toBe(
      'https://panel.example.com:8000/',
    )
    expect(guessPublishAccessUrl('uvicorn_selfsigned', 'panel.example.com', '', '', null)).toBe(
      'https://panel.example.com/',
    )
  })

  it('requires a valid port for http_direct', () => {
    expect(guessPublishAccessUrl('http_direct', '', '8000', '', settings())).toBe(
      'http://203.0.113.5:8000/',
    )
    expect(guessPublishAccessUrl('http_direct', '', '', '', settings())).toBeUndefined()
  })

  it('appends the access path for nginx modes only', () => {
    expect(guessPublishAccessUrl('nginx_le', 'panel.example.com', '8000', '443', null, 'panel')).toBe(
      'https://panel.example.com/panel/',
    )
  })
})

describe('panelDomainConflictsAzHosts', () => {
  it('normalizes case, port, scheme and trailing dot', () => {
    expect(panelDomainConflictsAzHosts('Panel.Example.com.', ['https://panel.example.com:443'])).toBe(
      true,
    )
  })

  it('does not match different hosts', () => {
    expect(panelDomainConflictsAzHosts('panel.example.com', ['vpn.example.com'])).toBe(false)
  })
})

describe('publish task error classification', () => {
  it('recognises a path-moved poll error', () => {
    const message = 'Ошибка опроса задачи: 404 not found'
    expect(isPublishPathMovedPollMessage(message, 'https://panel.example.com/')).toBe(true)
    expect(resolvePublishTaskErrorMessage(message, 'https://panel.example.com/')).toContain(
      PUBLISH_RESTART_WAIT_NOTICE,
    )
  })

  it('does not classify anything as moved without an expected address', () => {
    expect(isPublishPathMovedPollMessage('Ошибка опроса задачи: 404', null)).toBe(false)
  })

  it('treats lost start connections as transient', () => {
    expect(isPublishStartTransientError(new TypeError('Failed to fetch'))).toBe(true)
    expect(isPublishStartTransientError(new Error('Ошибка 400'))).toBe(false)
  })

  it('treats restart statuses as transient for polling', () => {
    expect(isPublishTransientRestartError({ status: 502 }, '')).toBe(true)
    expect(isPublishTransientRestartError({ status: 400 }, '')).toBe(false)
    expect(isPublishTransientRestartError(null, 'сервис перезапускается')).toBe(true)
  })
})
