import { describe, expect, it } from 'vitest'
import { currentDomainSslStatus } from './publishWizardUi'
import type { VpnNetworkDomainSslStatus } from '@/types'

const status: VpnNetworkDomainSslStatus = {
  domain: 'panel.example.com',
  has_letsencrypt: true,
  shared_domain_foreign_vhost: true,
  shared_domain_status_openvpn: false,
  az_vpn_host_conflict: true,
  az_vpn_hosts: ['az.example.com'],
  az_vpn_conflict_message: null,
}

describe('currentDomainSslStatus', () => {
  it('статус того же хоста применяется', () => {
    expect(currentDomainSslStatus(status, 'panel.example.com')).toEqual(status)
  })

  it('порт в введённом домене не мешает сверке', () => {
    expect(currentDomainSslStatus(status, 'panel.example.com:8443')).toEqual(status)
  })

  it('статус чужого домена отбрасывается', () => {
    expect(currentDomainSslStatus(status, 'other.example.com')).toBeNull()
  })

  it('пустой домен — статус не показывается (фолбэк на настройки панели)', () => {
    expect(currentDomainSslStatus(status, '')).toBeNull()
    expect(currentDomainSslStatus(status, '   ')).toBeNull()
  })

  it('null-статус остаётся null', () => {
    expect(currentDomainSslStatus(null, 'panel.example.com')).toBeNull()
  })
})
