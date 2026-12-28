/**
 * The active node is one panel-wide setting: another tab, admin, the Telegram bot or the Mini App
 * can switch it. Requests name the node this tab shows, and the server refuses them (409) when the
 * active node is a different one. Reads count too: a list read from another node would later be
 * saved over the shown one.
 */

const EXPECTED_NODE_HEADER = 'X-Expected-Node-Id'
const ACTIVE_NODE_CHANGED_CODE = 'active_node_changed'

let expectedNodeId: number | null = null
const listeners = new Set<() => void>()
let shownWaiters: (() => void)[] = []

export function setExpectedNodeId(id: number | null): void {
  expectedNodeId = id
}

export function applyExpectedNodeHeader(headers: Headers): void {
  if (expectedNodeId === null) return
  if (!headers.has(EXPECTED_NODE_HEADER)) headers.set(EXPECTED_NODE_HEADER, String(expectedNodeId))
}

/** Resolves once this tab knows its node again: the admin chose one, or the server is back on the shown one. */
export function whenNodeShown(): Promise<void> {
  return new Promise((resolve) => {
    shownWaiters.push(resolve)
  })
}

/** ``payload`` is the error body or its unwrapped ``detail``. */
export function isActiveNodeChangedPayload(payload: unknown): boolean {
  if (!payload || typeof payload !== 'object') return false
  const detail = 'detail' in payload ? payload.detail : payload
  return (
    typeof detail === 'object' &&
    detail !== null &&
    (detail as { code?: unknown }).code === ACTIVE_NODE_CHANGED_CODE
  )
}

export function onActiveNodeChanged(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function notifyActiveNodeChanged(): void {
  for (const listener of [...listeners]) listener()
}

/** A tab never swaps its node silently: unsaved forms would be applied to another server. */
function decideActiveNodeRefresh(
  shownNodeId: number | null,
  serverNodeId: number | null,
): 'show' | 'changed-elsewhere' {
  if (shownNodeId === null || serverNodeId === null || shownNodeId === serverNodeId) return 'show'
  return 'changed-elsewhere'
}

type ActiveNodeRefreshOutcome = 'show' | 'changed-elsewhere' | 'stale'

/**
 * Tracks the node a tab shows. A poll answered around an activation from this tab reports the
 * previous node and is dropped, so it is not mistaken for a switch made elsewhere.
 */
export function createActiveNodeTracker() {
  let shownNodeId: number | null = null
  let activationSeq = 0

  const show = (id: number | null) => {
    shownNodeId = id
    setExpectedNodeId(id)
    if (id === null) return
    const waiters = shownWaiters
    shownWaiters = []
    for (const resolve of waiters) resolve()
  }

  return {
    show,
    beginRefresh: (): number => activationSeq,
    classifyRefresh: (token: number, serverNodeId: number | null): ActiveNodeRefreshOutcome =>
      token !== activationSeq ? 'stale' : decideActiveNodeRefresh(shownNodeId, serverNodeId),
    beginActivation: (): void => {
      activationSeq += 1
    },
    finishActivation: (id: number | null): void => {
      activationSeq += 1
      show(id)
    },
    /** Deleting the node this tab shows is an activation from this tab: the server moves to its fallback. */
    beginDeletion: (id: number): boolean => {
      if (id !== shownNodeId) return false
      activationSeq += 1
      return true
    },
  }
}

type ActiveNodeTracker = ReturnType<typeof createActiveNodeTracker>

type ActiveNodeRefresh<T> =
  | { outcome: 'show' | 'changed-elsewhere'; active: T }
  | { outcome: 'stale' | 'failed' }

/** A failed poll changes nothing: forgetting the shown node would let the next poll switch the tab silently. */
export async function refreshActiveNode<T extends { node: { id: number } | null }>(
  tracker: ActiveNodeTracker,
  getActiveNode: () => Promise<T>,
): Promise<ActiveNodeRefresh<T>> {
  const token = tracker.beginRefresh()
  let active: T
  try {
    active = await getActiveNode()
  } catch {
    return { outcome: 'failed' }
  }
  const outcome = tracker.classifyRefresh(token, active.node?.id ?? null)
  return outcome === 'stale' ? { outcome } : { outcome, active }
}

type NodeDeletionOutcome<T, R> = { result: R } & ({ moved: false } | { moved: true; active: T | null })

/**
 * Deletes a node from this tab. When it is the node the tab shows, the tab moves to the node the
 * server made active instead (local or another VPN node), without the "changed elsewhere" warning.
 * If that node is unknown, the tab names no node in writes until the next poll shows one.
 */
export async function deleteNodeInTab<T extends { node: { id: number } | null }, R>(
  tracker: ActiveNodeTracker,
  id: number,
  deps: { deleteNode: (id: number) => Promise<R>; getActiveNode: () => Promise<T> },
): Promise<NodeDeletionOutcome<T, R>> {
  const deletingShown = tracker.beginDeletion(id)
  const result = await deps.deleteNode(id)
  if (!deletingShown) return { result, moved: false }
  let active: T | null = null
  try {
    active = await deps.getActiveNode()
  } catch {
    active = null
  }
  tracker.finishActivation(active?.node?.id ?? null)
  return { result, moved: true, active }
}

export function canReturnToShownNode(shownNodeId: number | null, nodes: { id: number }[]): boolean {
  return shownNodeId !== null && nodes.some((node) => node.id === shownNodeId)
}
