import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import * as api from '@/api/client'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import {
  createActiveNodeTracker,
  deleteNodeInTab,
  onActiveNodeChanged,
  readNodeChoice,
  refreshActiveNode,
  rememberLastNode,
  rememberTabNode,
  setChoosesOwnNode,
} from '@/lib/expectedNode'
import { sameSyncGroups } from '@/lib/nodeHa'
import type { ActiveNode, Node, NodeHaContext, NodeSyncGroup } from '@/types'

interface ActiveNodeState {
  node: Node | null
  ha: NodeHaContext | null
  defaultNodeId: number | null
}

const NO_NODE: ActiveNodeState = { node: null, ha: null, defaultNodeId: null }

function toState(active: ActiveNode | null): ActiveNodeState {
  if (!active) return NO_NODE
  return { node: active.node, ha: active.ha ?? null, defaultNodeId: active.default_node_id ?? null }
}

interface NodeContextValue {
  activeNode: Node | null
  activeNodeHa: NodeHaContext | null
  /** Node of regular users, the bot and the Mini App; null for non-admins. */
  defaultNodeId: number | null
  /** Active node switched elsewhere (other tab, admin, bot) while this tab still shows ``activeNode``. */
  activeNodeChangedElsewhere: Node | null
  adoptActiveNodeChangedElsewhere: () => void
  nodes: Node[]
  syncGroups: NodeSyncGroup[]
  syncGroupsLoaded: boolean
  syncGroupsError: string | null
  loading: boolean
  /** ``nodes`` not yet fetched for the signed-in user (always false for non-admins once checked). */
  nodesLoading: boolean
  refresh: () => Promise<void>
  refreshNodes: () => Promise<void>
  refreshSyncGroups: () => Promise<void>
  applySyncGroups: (groups: NodeSyncGroup[]) => void
  /** Opens the node in this tab only. */
  activate: (id: number) => Promise<void>
  /** Changes the node for regular users, the bot and the Mini App; this tab keeps its own. */
  makeDefault: (id: number) => Promise<void>
  /** Deleting the node this tab shows moves the tab to the main node. */
  deleteNode: (id: number) => Promise<{ message: string }>
}

/** Возврат на вкладку не перечитывает список узлов, если он только что загружен. */
const VISIBLE_NODES_MIN_GAP_MS = 15_000

/** Опрос чаще всего приносит те же данные: прежний объект не даёт страницам перерисоваться впустую. */
function keepIfSame<T>(prev: T, next: T): T {
  return JSON.stringify(prev) === JSON.stringify(next) ? prev : next
}

const NodeContext = createContext<NodeContextValue | null>(null)

export function NodeProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  const { warning } = useNotifications()
  // Тема, пояс и другие поля пользователя к узлам не относятся.
  const userId = user?.id ?? null
  const isAdmin = user?.role === 'admin'
  const [activeNode, setActiveNode] = useState<Node | null>(null)
  const [activeNodeHa, setActiveNodeHa] = useState<NodeHaContext | null>(null)
  const [defaultNodeId, setDefaultNodeId] = useState<number | null>(null)
  const [changedElsewhere, setChangedElsewhere] = useState<ActiveNodeState | null>(null)
  const trackerRef = useRef(createActiveNodeTracker())
  const [nodes, setNodes] = useState<Node[]>([])
  const [syncGroups, setSyncGroups] = useState<NodeSyncGroup[]>([])
  const [syncGroupsLoaded, setSyncGroupsLoaded] = useState(false)
  const [syncGroupsError, setSyncGroupsError] = useState<string | null>(null)
  const syncGroupsRef = useRef<NodeSyncGroup[]>([])
  const activateRequestRef = useRef(0)
  const nodesRequestRef = useRef(0)
  const nodesRequestedAtRef = useRef(0)
  const syncGroupsRequestRef = useRef(0)
  const [resolvedForUserId, setResolvedForUserId] = useState<number | null>(null)
  const [nodesResolvedForUserId, setNodesResolvedForUserId] = useState<number | null>(null)
  // Pages mount in the same render the user appears, before refresh() runs — loading must already be true then.
  const loading = userId != null && resolvedForUserId !== userId
  const nodesLoading = userId != null && nodesResolvedForUserId !== userId
  // A request started for the previous user may settle after logout → login.
  const currentUserIdRef = useRef<number | null>(null)
  currentUserIdRef.current = userId

  // Layout effect: pages send their first requests from effects, which run after it.
  useLayoutEffect(() => {
    setChoosesOwnNode(isAdmin)
    trackerRef.current.show(isAdmin && userId != null ? readNodeChoice(userId) : null)
  }, [userId, isAdmin])

  const showActiveNode = useCallback(
    (state: ActiveNodeState) => {
      trackerRef.current.show(state.node?.id ?? null)
      if (isAdmin && userId != null && state.node) rememberTabNode(userId, state.node.id)
      setActiveNode((prev) => keepIfSame(prev, state.node))
      setActiveNodeHa((prev) => keepIfSame(prev, state.ha))
      setDefaultNodeId(state.defaultNodeId)
      setChangedElsewhere(null)
    },
    [userId, isAdmin],
  )

  const refresh = useCallback(async () => {
    if (userId == null) {
      showActiveNode(NO_NODE)
      setResolvedForUserId(null)
      return
    }
    const isCurrentUser = () => currentUserIdRef.current === userId
    try {
      const tracker = trackerRef.current
      const result = await refreshActiveNode(tracker, () => api.getActiveNode())
      if (!isCurrentUser()) return
      if (result.outcome === 'unavailable') {
        const lostId = tracker.shownId()
        // Until the main node answers the tab keeps naming the lost one: nothing may land on another server silently.
        const main = await refreshActiveNode(tracker, () => api.getActiveNode(null))
        if (!isCurrentUser() || !('active' in main)) return
        if (tracker.shownId() !== lostId || main.active.node.id === lostId) return
        rememberLastNode(userId, null)
        showActiveNode(toState(main.active))
        warning(`Выбранный узел больше недоступен, открыт основной для пользователей: «${main.active.node.name}»`)
        return
      }
      if (result.outcome !== 'show' && result.outcome !== 'changed-elsewhere') return
      const state = toState(result.active)
      if (result.outcome === 'changed-elsewhere') setChangedElsewhere((prev) => keepIfSame(prev, state))
      else showActiveNode(state)
    } finally {
      if (isCurrentUser()) setResolvedForUserId(userId)
    }
  }, [userId, showActiveNode, warning])

  const refreshNodes = useCallback(async () => {
    if (!isAdmin) {
      nodesRequestRef.current += 1
      setNodes([])
      setNodesResolvedForUserId(userId)
      return
    }
    const requestId = ++nodesRequestRef.current
    nodesRequestedAtRef.current = Date.now()
    const isCurrentUser = () => currentUserIdRef.current === userId
    try {
      const list = await api.getNodes()
      if (requestId === nodesRequestRef.current && isCurrentUser()) {
        setNodes((prev) => keepIfSame(prev, list))
      }
    } finally {
      if (requestId === nodesRequestRef.current && isCurrentUser()) {
        setNodesResolvedForUserId(userId)
      }
    }
  }, [userId, isAdmin])

  const refreshSyncGroups = useCallback(async () => {
    if (!isAdmin) {
      syncGroupsRequestRef.current += 1
      syncGroupsRef.current = []
      setSyncGroups([])
      setSyncGroupsError(null)
      setSyncGroupsLoaded(false)
      return
    }
    const requestId = ++syncGroupsRequestRef.current
    const isCurrentUser = () => currentUserIdRef.current === userId
    try {
      const groups = await api.getNodeSyncGroups()
      if (requestId !== syncGroupsRequestRef.current || !isCurrentUser()) return
      const changed = !sameSyncGroups(syncGroupsRef.current, groups)
      syncGroupsRef.current = groups
      if (changed) setSyncGroups(groups)
      setSyncGroupsError(null)
      setSyncGroupsLoaded(true)
    } catch (err) {
      if (requestId === syncGroupsRequestRef.current && isCurrentUser()) {
        setSyncGroupsError(
          err instanceof api.ApiError ? err.message : 'Не удалось загрузить группы синхронизации',
        )
        setSyncGroupsLoaded(false)
      }
      throw err
    }
  }, [userId, isAdmin])

  const applySyncGroups = useCallback(
    (groups: NodeSyncGroup[]) => {
      syncGroupsRequestRef.current += 1
      const changed = !sameSyncGroups(syncGroupsRef.current, groups)
      syncGroupsRef.current = groups
      if (changed) setSyncGroups(groups)
      setSyncGroupsError(null)
      setSyncGroupsLoaded(true)
      // HA-роль активного узла живёт в /nodes/active: без refresh() readonly-режим и
      // HA-гарды отстают от только что сохранённой группы до следующего обновления групп.
      if (changed) void refresh()
    },
    [refresh],
  )

  const activate = useCallback(
    async (id: number) => {
      trackerRef.current.beginActivation()
      const requestId = ++activateRequestRef.current
      const data = await api.getActiveNode(id)
      if (requestId !== activateRequestRef.current || currentUserIdRef.current !== userId || userId == null) return
      trackerRef.current.finishActivation(data.node.id)
      showActiveNode(toState(data))
      rememberLastNode(userId, data.node.id)
      await Promise.all([
        refreshNodes().catch(() => {}),
        refreshSyncGroups().catch(() => {}),
      ])
    },
    [userId, refreshNodes, refreshSyncGroups, showActiveNode],
  )

  const makeDefault = useCallback(async (id: number) => {
    const data = await api.activateNode(id)
    // Polls answered around this call still report the previous main node.
    trackerRef.current.beginActivation()
    setDefaultNodeId(data.default_node_id ?? id)
  }, [])

  const deleteNode = useCallback(
    async (id: number) => {
      const outcome = await deleteNodeInTab(trackerRef.current, id, {
        deleteNode: api.deleteNode,
        getActiveNode: () => api.getActiveNode(null),
      })
      setNodes((prev) => prev.filter((node) => node.id !== id))
      if (outcome.moved) {
        if (userId != null) rememberLastNode(userId, null)
        showActiveNode(toState(outcome.active))
      } else {
        setChangedElsewhere((prev) => (prev?.node?.id === id ? null : prev))
      }
      return outcome.result
    },
    [userId, showActiveNode],
  )

  const adoptActiveNodeChangedElsewhere = useCallback(() => {
    if (changedElsewhere) showActiveNode(changedElsewhere)
  }, [changedElsewhere, showActiveNode])

  useEffect(() => {
    refresh()
  }, [refresh])

  useEffect(() => onActiveNodeChanged(() => void refresh()), [refresh])

  useEffect(() => {
    void refreshNodes().catch(() => {})
  }, [refreshNodes])

  useEffect(() => {
    void refreshSyncGroups().catch(() => {})
  }, [refreshSyncGroups])

  useIntervalWhenVisible(
    () => {
      void refresh()
      if (isAdmin) {
        void refreshNodes().catch(() => {})
        if (!syncGroupsLoaded) void refreshSyncGroups().catch(() => {})
      }
    },
    45_000,
    {
      enabled: userId != null,
      onBecomeVisible: () => {
        // Активный узел проверяем всегда: его могли сменить в соседней вкладке.
        void refresh()
        if (isAdmin) {
          if (Date.now() - nodesRequestedAtRef.current >= VISIBLE_NODES_MIN_GAP_MS) {
            void refreshNodes().catch(() => {})
          }
          if (!syncGroupsLoaded) void refreshSyncGroups().catch(() => {})
        }
      },
    },
  )

  const value = useMemo(
    () => ({
      activeNode,
      activeNodeHa,
      defaultNodeId,
      activeNodeChangedElsewhere: changedElsewhere?.node ?? null,
      adoptActiveNodeChangedElsewhere,
      nodes,
      syncGroups,
      syncGroupsLoaded,
      syncGroupsError,
      loading,
      nodesLoading,
      refresh,
      refreshNodes,
      refreshSyncGroups,
      applySyncGroups,
      activate,
      makeDefault,
      deleteNode,
    }),
    [
      activeNode,
      activeNodeHa,
      defaultNodeId,
      changedElsewhere,
      adoptActiveNodeChangedElsewhere,
      nodes,
      syncGroups,
      syncGroupsLoaded,
      syncGroupsError,
      loading,
      nodesLoading,
      refresh,
      refreshNodes,
      refreshSyncGroups,
      applySyncGroups,
      activate,
      makeDefault,
      deleteNode,
    ],
  )

  return <NodeContext.Provider value={value}>{children}</NodeContext.Provider>
}

export function useNode() {
  const ctx = useContext(NodeContext)
  if (!ctx) throw new Error('useNode must be used within NodeProvider')
  return ctx
}
