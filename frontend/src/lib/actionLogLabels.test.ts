import { describe, expect, it } from 'vitest'
import { actionLogLabel } from './actionLogLabels'

const cyrillic = (value: string) => /[А-Яа-яЁё]/.test(value)

describe('actionLogLabel', () => {
  const codes = [
    'login_success',
    'user_suspend',
    'user_resume',
    'user_extend',
    'user_traffic_counter_reset',
    'user_provision_create',
    'user_provision_update',
    'access_request_approve',
    'access_request_reject',
    'portal_publish',
    'awg2_temp_block',
    'awg2_perm_block',
    'awg2_unblock',
    'openvpn_mtu',
    'openvpn_set_access_until',
    'wg_set_access_until',
    'awg2_set_access_until',
    'node_mtls_disable',
    'portal_app_links_update',
    'server_config_queued',
    'settings_change',
    'edit_files_transfer',
    'config_update',
    'config_import',
    'config_sync',
    'config_bulk_op',
    'config_tag_create',
    'config_tag_update',
    'config_tag_delete',
    'config_tag_assign',
  ]

  for (const code of codes) {
    it(`prints ${code} in Russian`, () => {
      const label = actionLogLabel(code)
      expect(cyrillic(label)).toBe(true)
      expect(label).not.toBe(code.replace(/_/g, ' '))
    })
  }

  it('describes bulk operations from the shared map', () => {
    expect(actionLogLabel('user_bulk_suspend')).toBe('Массовая операция: приостановка абонента')
    expect(actionLogLabel('user_bulk_unknown_thing')).toContain('Массовая операция')
  })

  it('falls back to a readable code for unknown actions', () => {
    expect(actionLogLabel('some_new_action')).toBe('some new action')
    expect(actionLogLabel('')).toBe('—')
  })
})
