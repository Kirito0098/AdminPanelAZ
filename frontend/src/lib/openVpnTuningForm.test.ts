import { describe, expect, it } from 'vitest'
import {
  computeMtuChanges,
  mergeOpenVpnTuningForm,
  mtuInputFromState,
  parseMtuInput,
  syncFieldsForAction,
  toggleChangeNeeded,
  toggleValueFromState,
  type OpenVpnTuningFormState,
} from './openVpnTuningForm'
import type { OpenVpnTuningState } from '@/types'

function state(overrides: Partial<OpenVpnTuningState> = {}): OpenVpnTuningState {
  return {
    duplicate_cn: 'off',
    logs: 'off',
    dco: 'off',
    patch: { custom_binary: false, in_use: false },
    protocols: [{ unit: 'openvpn-server@udp', enabled: true }],
    update_timer: true,
    confs: ['antizapret-udp.conf'],
    warnings: [],
    restarted: [],
    mtu_openvpn: 1420,
    mtu_wireguard: 1420,
    ...overrides,
  }
}

function form(overrides: Partial<OpenVpnTuningFormState> = {}): OpenVpnTuningFormState {
  return {
    duplicate: true,
    logs: false,
    mtuOpenvpn: '1420',
    mtuWireguard: '1420',
    dco: true,
    patchAlgorithm: '2',
    protocols: { 'openvpn-server@udp': true },
    ...overrides,
  }
}

describe('OpenVPN tuning: mixed/unknown и MTU', () => {
  it('считает изменение переключателя относительно фактического состояния', () => {
    expect(toggleChangeNeeded(false, 'off')).toBe(false)
    expect(toggleChangeNeeded(true, 'on')).toBe(false)
    expect(toggleChangeNeeded(true, 'off')).toBe(true)
    expect(toggleChangeNeeded(false, 'on')).toBe(true)
    expect(toggleChangeNeeded(false, 'mixed')).toBe(true)
    expect(toggleChangeNeeded(false, 'unknown')).toBe(true)
  })

  it('не подменяет mixed/null в MTU значением 1420', () => {
    expect(mtuInputFromState(1420)).toBe('1420')
    expect(mtuInputFromState('mixed')).toBe('')
    expect(mtuInputFromState(null)).toBe('')
    expect(toggleValueFromState('mixed')).toBe(false)
    expect(toggleValueFromState('on')).toBe(true)
  })

  it('валидирует MTU и не превращает пустую строку в 0', () => {
    expect(parseMtuInput('')).toEqual({ empty: true, value: null, error: false })
    expect(parseMtuInput(' 1380 ')).toEqual({ empty: false, value: 1380, error: false })
    expect(parseMtuInput('1279').error).toBe(true)
    expect(parseMtuInput('1421').error).toBe(true)
    expect(parseMtuInput('0').error).toBe(true)
    expect(parseMtuInput('abc').error).toBe(true)
    expect(parseMtuInput('1380.5').error).toBe(true)
  })

  it('строит изменения MTU только по реально изменённым полям', () => {
    expect(computeMtuChanges(state(), '1420', '1420')).toEqual({
      changes: {},
      dirty: false,
      invalid: false,
    })
    expect(computeMtuChanges(state({ mtu_openvpn: 'mixed', mtu_wireguard: null }), '1380', '')).toEqual({
      changes: { openvpn: 1380 },
      dirty: true,
      invalid: false,
    })
    expect(computeMtuChanges(state(), '1380', '').changes).toEqual({ openvpn: 1380 })
    expect(computeMtuChanges(state(), '', '').dirty).toBe(false)
    expect(computeMtuChanges(state(), '9999', '').invalid).toBe(true)
  })
})

describe('OpenVPN tuning: сохранение несохранённых полей после действий', () => {
  it('MTU/DCO/протоколы обновляют только свои поля, patch не трогает форму', () => {
    expect(syncFieldsForAction('mtu')).toEqual(['mtu'])
    expect(syncFieldsForAction('dco')).toEqual(['dco'])
    expect(syncFieldsForAction('protocols')).toEqual(['protocols'])
    expect(syncFieldsForAction('patch')).toEqual([])
    expect(syncFieldsForAction('restore')).toEqual(['toggles'])
  })

  it('после MTU несохранённый logs остаётся включённым', () => {
    const current = form({ logs: true, mtuOpenvpn: '1380' })
    const merged = mergeOpenVpnTuningForm(
      current,
      state({ logs: 'off', mtu_openvpn: 1380 }),
      ['mtu'],
    )

    expect(merged.logs).toBe(true)
    expect(merged.mtuOpenvpn).toBe('1380')
  })

  it('после применения tuning переключатели берутся из ответа сервера', () => {
    const current = form({ duplicate: true, logs: true })
    const merged = mergeOpenVpnTuningForm(
      current,
      state({ duplicate_cn: 'on', logs: 'off' }),
      ['toggles'],
    )

    expect(merged.duplicate).toBe(true)
    expect(merged.logs).toBe(false)
  })
})
