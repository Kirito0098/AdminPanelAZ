import type { Node } from '@/types'

export function protocolEnabled(
  isEnabled: (key: string) => boolean,
  featureKeys: string[],
): boolean {
  return featureKeys.some((key) => isEnabled(key))
}

export function nodesMissingAwg2(nodes: Node[], selectedIds: number[]): Node[] {
  return nodes.filter((n) => selectedIds.includes(n.id) && n.awg2_installed !== true)
}
