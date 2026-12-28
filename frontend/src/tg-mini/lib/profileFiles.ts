import { isAzProfile, isVpnProfile } from '@/lib/configCardUtils'
import { protocolKey, protocolLabel } from '@/lib/vpnTypes'
import type { TgMiniConfigFile } from '@/types'

export type ProfileRoute = 'antizapret' | 'vpn'

type ProfileFileLike = {
  path: string
  variant: string
  protocol: string
  filename: string
}

function toProfileFileLike(file: TgMiniConfigFile): ProfileFileLike {
  return {
    path: file.path,
    variant: file.variant ?? '',
    protocol: file.protocol ?? '',
    filename: file.filename ?? '',
  }
}

export function profileRouteForFile(file: TgMiniConfigFile): ProfileRoute {
  const adapted = toProfileFileLike(file)
  if (isAzProfile(adapted)) return 'antizapret'
  if (isVpnProfile(adapted)) return 'vpn'
  return 'vpn'
}

export function splitProfileFilesByRoute(files: TgMiniConfigFile[]) {
  const antizapret: TgMiniConfigFile[] = []
  const vpn: TgMiniConfigFile[] = []

  for (const file of files) {
    if (profileRouteForFile(file) === 'antizapret') {
      antizapret.push(file)
    } else {
      vpn.push(file)
    }
  }

  return { antizapret, vpn }
}

export function profileRouteLabel(route: ProfileRoute): string {
  return route === 'antizapret' ? 'AntiZapret' : 'VPN'
}

export function profileRouteHint(route: ProfileRoute): string {
  return route === 'antizapret'
    ? 'Только заблокированные сайты'
    : 'Весь трафик'
}

/** Short “who is this file for” hint under .conf / .vpn (and similar). */
export function profileFormatHint(file: TgMiniConfigFile): string | null {
  const name = (file.download_filename || file.filename || file.path || '').toLowerCase()
  const protocol = protocolKey(file.protocol || '')

  if (name.endsWith('.vpn') || name.includes('vpnuri') || name.endsWith('-vpnuri.txt')) {
    return 'Приложение AmneziaVPN'
  }

  if (name.endsWith('.conf')) {
    if (protocol === 'amneziawg2' || /awg2|amneziawg-?2/.test(name)) {
      return `${protocolLabel('amneziawg2')} — приложение AmneziaWG`
    }
    if (protocol === 'amneziawg' || (protocol === '' && /awg|amnezia/.test(name))) {
      return `${protocolLabel('amneziawg')} — приложение AmneziaWG`
    }
    if (protocol === 'wireguard' || (protocol === '' && name.startsWith('wg-'))) {
      return `${protocolLabel('wireguard')} — приложение WireGuard`
    }
  }

  if (name.endsWith('.ovpn') || protocol === 'openvpn') {
    return 'Профиль OpenVPN — приложение OpenVPN Connect'
  }

  return null
}
