/** Каталог профилей AntiZapret под client/ — не совпадает с корнем /root/antizapret/setup. */
export const AZ_PROFILE_DIR = /\/(?:openvpn|wireguard|amneziawg)\/antizapret(?:[-/]|$)/
export const VPN_PROFILE_DIR = /\/(?:openvpn|wireguard|amneziawg)\/vpn(?:[-/]|$)/

function normalizePath(path: string): string {
  return path.replace(/\\/g, '/')
}

export function isAzProfileVariant(variant: string, path: string): boolean {
  if (variant.includes('antizapret')) return true
  return AZ_PROFILE_DIR.test(normalizePath(path))
}

export function isVpnProfileVariant(variant: string, path: string): boolean {
  if (isAzProfileVariant(variant, path)) return false
  if (variant === 'vpn' || variant.startsWith('vpn-')) return true
  return VPN_PROFILE_DIR.test(normalizePath(path))
}
