import { CLIENT_NAME_RE } from '@/lib/clientName'
import { isAzProfileVariant } from '@/lib/profilePaths'
import type { VpnConfig } from '@/types'

type ProfileFile = VpnConfig['profile_files'][number]

function sanitizeClientName(clientName: string): string {
  const name = clientName.trim()
  return CLIENT_NAME_RE.test(name) ? name : 'client'
}

/** OpenVPN transport encoded as the trailing `-udp` / `-tcp` token (optional `.ovpn`). */
export function openvpnTransportFromName(name?: string | null): 'udp' | 'tcp' | null {
  const normalized = (name || '').trim().toLowerCase().replace(/\.ovpn$/, '')
  if (normalized.endsWith('-udp')) return 'udp'
  if (normalized.endsWith('-tcp')) return 'tcp'
  return null
}

function parseProfileLocation(path: string): { protocol: string; variant: string } {
  const normalized = path.replace(/\\/g, '/')
  const marker = '/client/'
  const idx = normalized.indexOf(marker)
  if (idx === -1) return { protocol: '', variant: '' }
  const tail = normalized.slice(idx + marker.length).split('/')
  return { protocol: tail[0] ?? '', variant: tail[1] ?? '' }
}

function isAzProfile(variant: string, path: string): boolean {
  return isAzProfileVariant(variant, path)
}

function openvpnSuffix(variant: string, path: string): string {
  const fileName = path.replace(/\\/g, '/').split('/').pop() || ''
  const transport = openvpnTransportFromName(variant) ?? openvpnTransportFromName(fileName)
  return transport ? `-${transport}` : ''
}

function buildProfileDownloadFilename(
  clientName: string,
  file: Pick<ProfileFile, 'protocol' | 'variant' | 'path'>,
): string {
  const safeName = sanitizeClientName(clientName)
  const location = parseProfileLocation(file.path)
  const protocol = (file.protocol || location.protocol).toLowerCase()
  const variant = file.variant || location.variant
  const profilePrefix = isAzProfile(variant, file.path) ? 'AZ' : 'VPN'

  if (protocol === 'openvpn') {
    return `${profilePrefix}-${safeName}${openvpnSuffix(variant, file.path)}.ovpn`
  }
  if (protocol === 'wireguard') {
    return `WG-${profilePrefix}-${safeName}.conf`
  }
  if (protocol === 'amneziawg') {
    return `AWG-${profilePrefix}-${safeName}.conf`
  }
  if (protocol === 'amneziawg2') {
    const pathName = (file.path.split('/').pop() || '').toLowerCase()
    if (pathName.endsWith('-am.conf') || pathName.endsWith('.conf')) {
      return `AWG2-${profilePrefix}-${safeName}.conf`
    }
    if (pathName.endsWith('.vpn')) {
      return `AWG2-${profilePrefix}-${safeName}.vpn`
    }
    if (pathName.includes('vpnuri') || pathName.endsWith('.txt')) {
      return `AWG2-${profilePrefix}-${safeName}-vpnuri.txt`
    }
    return file.path.split('/').pop() || `AWG2-${profilePrefix}-${safeName}.conf`
  }

  const fallback = file.path.split('/').pop()
  return fallback || `${profilePrefix}-${safeName}.txt`
}

export function getProfileDownloadFilename(clientName: string, file: ProfileFile): string {
  return file.download_filename || buildProfileDownloadFilename(clientName, file)
}

export function parseContentDispositionFilename(header: string | null): string | null {
  if (!header) return null
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim())
    } catch {
      return utf8Match[1].trim()
    }
  }
  const quotedMatch = /filename="([^"]+)"/i.exec(header)
  if (quotedMatch?.[1]) return quotedMatch[1]
  const plainMatch = /filename=([^;]+)/i.exec(header)
  return plainMatch?.[1]?.trim() ?? null
}
