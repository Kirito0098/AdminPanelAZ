import { describe, expect, it } from 'vitest'
import { buildApproveRequestPayload } from './approveRequestPayload'

describe('buildApproveRequestPayload', () => {
  it('forwards all approval fields for a provision plan', () => {
    expect(
      buildApproveRequestPayload({
        mode: 'provision',
        username: 'ivan',
        client_base_name: 'ivan-base',
        node_ids: [1],
        protocols: ['openvpn'],
        config_count: 2,
        config_quota: 5,
        access_until: '2026-12-31T20:59:59.999Z',
        panel_login_enabled: true,
        password: 'StrongPass1',
        preset_id: null,
      }),
    ).toEqual({
      node_ids: [1],
      protocols: ['openvpn'],
      config_count: 2,
      username: 'ivan',
      access_until: '2026-12-31T20:59:59.999Z',
      client_base_name: 'ivan-base',
      config_quota: 5,
      panel_login_enabled: true,
      password: 'StrongPass1',
    })
  })

  it('forwards quota, login and password for config binding', () => {
    expect(
      buildApproveRequestPayload({
        mode: 'from_existing',
        username: 'ivan',
        config_ids: [4, 5],
        config_quota: 5,
        access_until: null,
        panel_login_enabled: true,
        password: 'StrongPass1',
      }),
    ).toEqual({
      config_ids: [4, 5],
      username: 'ivan',
      access_until: null,
      config_quota: 5,
      panel_login_enabled: true,
      password: 'StrongPass1',
    })
  })

  it('does not send a password when panel login is disabled', () => {
    const payload = buildApproveRequestPayload({
      mode: 'from_existing',
      username: 'ivan',
      config_ids: [4],
      panel_login_enabled: false,
      password: 'ignored',
    })
    expect(payload.panel_login_enabled).toBe(false)
    expect(payload.password).toBeNull()
  })

  it('keeps preset_id when a preset is selected', () => {
    const payload = buildApproveRequestPayload({
      mode: 'provision',
      username: 'ivan',
      client_base_name: 'ivan-base',
      node_ids: [1],
      protocols: ['wireguard'],
      config_count: 1,
      preset_id: 9,
      panel_login_enabled: false,
    })
    expect(payload.preset_id).toBe(9)
    expect(payload.client_base_name).toBe('ivan-base')
  })
})
