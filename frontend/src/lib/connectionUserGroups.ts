import { userGroupKey, userGroupLabel } from './userGrouping'

/** Minimal shape the NOC connection list needs for per-user grouping. */
interface OwnerGroupableConnection {
  ownerId?: number | null
  ownerName?: string | null
  protocol: string
  online: boolean
  rx: number
  tx: number
  nodeName?: string | null
  activeNodeName?: string | null
  sortTime: number
  rxBps?: number | null
  txBps?: number | null
  durationSec?: number | null
}

/** Те же ключи, что у сортировки списка подключений (NocSortKey). */
interface OwnerGroupSort {
  key: 'client' | 'traffic' | 'time' | 'rate' | 'duration'
  dir: 'asc' | 'desc'
}

interface ConnectionOwnerGroup<T extends OwnerGroupableConnection> {
  key: string
  ownerId: number | null
  ownerName: string
  rows: T[]
  connectionsCount: number
  onlineCount: number
  rx: number
  tx: number
  protocols: string[]
  nodes: string[]
  lastActivity: number
}

function groupSortValue<T extends OwnerGroupableConnection>(
  group: ConnectionOwnerGroup<T>,
  key: OwnerGroupSort['key'],
): number {
  if (key === 'traffic') return group.rx + group.tx
  if (key === 'time') return group.lastActivity
  if (key === 'rate') {
    return group.rows.reduce((sum, row) => sum + (row.rxBps ?? 0) + (row.txBps ?? 0), 0)
  }
  return group.rows.reduce((max, row) => Math.max(max, row.durationSec ?? -1), -1)
}

/** Без `sort` — онлайн, затем трафик, затем имя; с `sort` — по выбранному полю списка. */
export function groupConnectionsByOwner<T extends OwnerGroupableConnection>(
  rows: T[],
  sort?: OwnerGroupSort,
): ConnectionOwnerGroup<T>[] {
  const groups = new Map<string, ConnectionOwnerGroup<T>>()

  for (const row of rows) {
    const key = userGroupKey(row.ownerId)
    let group = groups.get(key)
    if (!group) {
      group = {
        key,
        ownerId: row.ownerId ?? null,
        ownerName: userGroupLabel(row.ownerName),
        rows: [],
        connectionsCount: 0,
        onlineCount: 0,
        rx: 0,
        tx: 0,
        protocols: [],
        nodes: [],
        lastActivity: 0,
      }
      groups.set(key, group)
    }
    group.rows.push(row)
    group.connectionsCount += 1
    if (row.online) group.onlineCount += 1
    group.rx += row.rx
    group.tx += row.tx
    if (!group.protocols.includes(row.protocol)) group.protocols.push(row.protocol)
    const node = row.activeNodeName || row.nodeName
    if (node && !group.nodes.includes(node)) group.nodes.push(node)
    group.lastActivity = Math.max(group.lastActivity, row.sortTime)
  }

  if (sort) {
    const factor = sort.dir === 'asc' ? 1 : -1
    return [...groups.values()].sort((a, b) => {
      const cmp =
        sort.key === 'client'
          ? a.ownerName.localeCompare(b.ownerName, 'ru')
          : groupSortValue(a, sort.key) - groupSortValue(b, sort.key)
      return cmp * factor || a.ownerName.localeCompare(b.ownerName, 'ru')
    })
  }

  return [...groups.values()].sort(
    (a, b) =>
      b.onlineCount - a.onlineCount ||
      b.rx + b.tx - (a.rx + a.tx) ||
      a.ownerName.localeCompare(b.ownerName, 'ru'),
  )
}
