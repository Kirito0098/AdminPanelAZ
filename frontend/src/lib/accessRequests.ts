/** Протоколы, которые можно включить в план абонента и unlock-ключ. */
export const REQUEST_PROTOCOLS: { id: string; featureKeys: string[] }[] = [
  { id: 'wireguard', featureKeys: ['wireguard', 'amneziawg'] },
  { id: 'openvpn', featureKeys: ['openvpn'] },
  { id: 'amneziawg2', featureKeys: ['awg2'] },
]
