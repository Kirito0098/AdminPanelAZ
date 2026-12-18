import type { Node } from '@/types'

export function protocolEnabled(
  isEnabled: (key: string) => boolean,
  featureKeys: string[],
): boolean {
  return featureKeys.some((key) => isEnabled(key))
}

// awg2_installed is boolean | null: null/undefined means unknown (old agent or failed probe),
// not "not installed". Only an explicit false blocks AWG 2.0.
export function nodesMissingAwg2(nodes: Node[], selectedIds: number[]): Node[] {
  return nodes.filter((n) => selectedIds.includes(n.id) && n.awg2_installed === false)
}

export function nodesAwg2Unknown(nodes: Node[], selectedIds: number[]): Node[] {
  return nodes.filter((n) => selectedIds.includes(n.id) && n.awg2_installed == null)
}
