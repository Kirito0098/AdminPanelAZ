import type { PortalFileMeta } from '@/api/client'
import { openvpnTransportFromName } from '@/lib/profileDownloadName'

export type OpenVpnTransport = 'both' | 'udp' | 'tcp'

export const OPENVPN_TRANSPORT_ORDER: OpenVpnTransport[] = ['both', 'udp', 'tcp']

export const OPENVPN_TRANSPORT_LABEL: Record<OpenVpnTransport, string> = {
  both: 'UDP+TCP',
  udp: 'UDP',
  tcp: 'TCP',
}

/** Метаданные бэкенда надёжнее имени файла; без них (старый бэкенд) разбираем `filename`. */
export function openvpnTransportOf(file: PortalFileMeta): OpenVpnTransport {
  return file.transport ?? openvpnTransportFromName(file.filename) ?? 'both'
}

/** AZ-test1-udp.ovpn / VPN-test1.ovpn → family key AZ-test1 / VPN-test1 */
export function openvpnFamilyKey(file: PortalFileMeta): string {
  if (file.client_name) {
    const prefix = /^(AZ|VPN)-/.exec(file.filename)?.[0] ?? ''
    return `${prefix}${file.client_name}`
  }
  return file.filename.replace(/-(udp|tcp)\.ovpn$/i, '').replace(/\.ovpn$/i, '')
}

export type OpenVpnFamilyGroup = {
  key: string
  title: string
  byTransport: Partial<Record<OpenVpnTransport, PortalFileMeta>>
}

export function groupOpenVpnFiles(files: PortalFileMeta[]): OpenVpnFamilyGroup[] {
  const map = new Map<string, OpenVpnFamilyGroup>()
  for (const file of files) {
    const key = openvpnFamilyKey(file)
    const transport = openvpnTransportOf(file)
    let group = map.get(key)
    if (!group) {
      group = { key, title: key, byTransport: {} }
      map.set(key, group)
    }
    group.byTransport[transport] = file
  }
  return [...map.values()].sort((a, b) => {
    const rank = (k: string) => (k.startsWith('AZ-') ? 0 : k.startsWith('VPN-') ? 1 : 2)
    return rank(a.key) - rank(b.key) || a.key.localeCompare(b.key)
  })
}

export function defaultTransport(group: OpenVpnFamilyGroup): OpenVpnTransport {
  for (const t of OPENVPN_TRANSPORT_ORDER) {
    if (group.byTransport[t]) return t
  }
  return 'both'
}
