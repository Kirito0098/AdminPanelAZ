import { describe, expect, it } from 'vitest'
import { resolveWarpKeySource } from './SettingsTab'

describe('resolveWarpKeySource', () => {
  it('системный warp.conf → AntiZapret', () => {
    expect(resolveWarpKeySource('/etc/wireguard/warp.conf')).toBe('system')
  })

  it('локальный wgcf → wgcf (локальный)', () => {
    expect(resolveWarpKeySource('/root/warper/wgcf/wgcf-profile.conf')).toBe('wgcf')
  })

  it('/root/wgcf-profile.conf → wgcf в /root', () => {
    expect(resolveWarpKeySource('/root/wgcf-profile.conf')).toBe('root')
  })

  it('local и пустое значение → Автовыбор', () => {
    expect(resolveWarpKeySource('local')).toBe('auto')
    expect(resolveWarpKeySource('')).toBeNull()
    expect(resolveWarpKeySource(undefined)).toBeNull()
  })
})
