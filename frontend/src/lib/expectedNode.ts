/**
 * The active node is one panel-wide setting: another tab, admin, the Telegram bot or the Mini App
 * can switch it. Requests name the node this tab shows, and the server refuses them (409) when the
 * active node is a different one. Reads count too: a list read from another node would later be
 * saved over the shown one.
 *
 * A web-panel admin picks the node per tab instead: requests name it as the node to work with, and
 * the panel-wide one (used by regular users, the bot and the Mini App) stays as it is.
 */

import { createStorage } from '@/lib/safeStorage'

const EXPECTED_NODE_HEADER = 'X-Expected-Node-Id'
const ACTIVE_NODE_CHANGED_CODE = 'active_node_changed'
export const WORK_NODE_HEADER = 'X-Work-Node-Id'
const WORK_NODE_UNAVAILABLE_CODE = 'work_node_unavailable'

let expectedNodeId: number | null = null
let choosesOwnNode = false
const listeners = new Set<() => void>()
let shownWaiters: (() => void)[] = []

export function setExpectedNodeId(id: number | null): void {
  expectedNodeId = id
}

export function setChoosesOwnNode(value: boolean): void {
  choosesOwnNode = value
}

export function applyExpectedNodeHeader(headers: Headers): void {
  if (expectedNodeId === null) return
  const name = choosesOwnNode ? WORK_NODE_HEADER : EXPECTED_NODE_HEADER
  if (!headers.has(name)) headers.set(name, String(expectedNodeId))
}

/** A 401 renews credentials, not the target. An empty work header explicitly requests the main node. */
export function restoreNodeHeaders(headers: Headers, original: Headers): void {
  for (const name of [WORK_NODE_HEADER, EXPECTED_NODE_HEADER]) {
    const value = original.get(name)
    if (value === null) headers.delete(name)
    else headers.set(name, value)
  }
}

const lastChoice = createStorage('az-node')
// A reload must not move the tab to the node picked in a neighbouring one.
const tabChoice = createStorage('az-node', 'sessionStorage')

/** Node this tab worked with before a reload, or the last one the admin chose for a new tab. */
export function readNodeChoice(userId: number): number | null {
  const id = Number(tabChoice.read(String(userId)) || lastChoice.read(String(userId)))
  return Number.isSafeInteger(id) && id > 0 ? id : null
}

export function rememberTabNode(userId: number, id: number): void {
  tabChoice.write(String(userId), String(id))
}

/** ``null`` — new tabs open the main node again. */
export function rememberLastNode(userId: number, id: number | null): void {
  lastChoice.write(String(userId), id === null ? '' : String(id))
}

/** Resolves once this tab knows its node again: the admin chose one, or the server is back on the shown one. */
export function whenNodeShown(): Promise<void> {
  return new Promise((resolve) => {
    shownWaiters.push(resolve)
  })
}

/** ``payload`` is the error body or its unwrapped ``detail``. */
function hasErrorCode(payload: unknown, code: string): boolean {
  if (!payload || typeof payload !== 'object') return false
  const detail = 'detail' in payload ? payload.detail : payload
  return typeof detail === 'object' && detail !== null && (detail as { code?: unknown }).code === code
}

export function isActiveNodeChangedPayload(payload: unknown): boolean {
  return hasErrorCode(payload, ACTIVE_NODE_CHANGED_CODE)
}

/** The node of this tab was deleted, turned off or became a replica. */
function isWorkNodeUnavailablePayload(payload: unknown): boolean {
  return hasErrorCode(payload, WORK_NODE_UNAVAILABLE_CODE)
}

/** The request was refused because of its node, not because of what it asked for. */
export function isNodeConflictPayload(payload: unknown): boolean {
  return isActiveNodeChangedPayload(payload) || isWorkNodeUnavailablePayload(payload)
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
    shownId: (): number | null => shownNodeId,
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
  | { outcome: 'stale' | 'failed' | 'unavailable' }

/** A failed poll changes nothing: forgetting the shown node would let the next poll switch the tab silently. */
export async function refreshActiveNode<T extends { node: { id: number } | null }>(
  tracker: ActiveNodeTracker,
  getActiveNode: () => Promise<T>,
): Promise<ActiveNodeRefresh<T>> {
  const token = tracker.beginRefresh()
  let active: T
  try {
    active = await getActiveNode()
  } catch (error) {
    if (token !== tracker.beginRefresh()) return { outcome: 'stale' }
    return { outcome: isWorkNodeUnavailablePayload((error as { payload?: unknown }).payload) ? 'unavailable' : 'failed' }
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
