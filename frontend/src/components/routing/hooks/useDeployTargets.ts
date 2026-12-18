import { useCallback, useEffect, useRef, useState } from 'react'
import type { MutableRefObject } from 'react'
import type { CidrDeployPreview } from '@/types'

interface Args {
  activeNodeId: number | undefined
  /** A changed provider selection invalidates a preview built for the old one. */
  selectedProviderFiles: string[] | null
  /** Set by requestRollback, read when the rollback task completes. */
  pendingRollbackStampRef: MutableRefObject<string | null>
  /** Latest stamp reported by a completed rollback task. */
  recentRollbackStamp: string | null
  /** Bumped when a pipeline task finishes: artifacts may have changed. */
  lastTaskFinishedAt: number
}

/** Deploy targets, deploy preview and rollback-backup selection. */
export function useDeployTargets({
  activeNodeId,
  selectedProviderFiles,
  pendingRollbackStampRef,
  recentRollbackStamp,
  lastTaskFinishedAt,
}: Args) {
  const [deployAllOnline, setDeployAllOnline] = useState(false)
  const [deployTargetNodeIds, setDeployTargetNodeIds] = useState<number[]>([])
  const [deployPreview, setDeployPreview] = useState<CidrDeployPreview | null>(null)
  const [deployPreviewLoading, setDeployPreviewLoading] = useState(false)
  const [rollbackStamp, setRollbackStamp] = useState<string | null>(null)
  const lastActiveNodeIdRef = useRef<number | undefined>(undefined)

  useEffect(() => {
    if (activeNodeId == null) return
    if (lastActiveNodeIdRef.current === activeNodeId) {
      if (deployTargetNodeIds.length === 0) {
        setDeployTargetNodeIds([activeNodeId])
      }
      return
    }
    lastActiveNodeIdRef.current = activeNodeId
    setDeployTargetNodeIds([activeNodeId])
    setDeployPreview(null)
  }, [activeNodeId, deployTargetNodeIds.length])

  // A deploy preview describes exactly the targets it was built for: a changed selection
  // or node, or a finished pipeline task that may have changed artifacts, invalidates it.
  useEffect(() => {
    setDeployPreview(null)
  }, [deployAllOnline, deployTargetNodeIds, selectedProviderFiles, lastTaskFinishedAt])

  const requestRollbackSelection = useCallback(
    (stamp: string) => {
      pendingRollbackStampRef.current = stamp
      setRollbackStamp(stamp)
    },
    [pendingRollbackStampRef],
  )

  return {
    deployAllOnline,
    setDeployAllOnline,
    deployTargetNodeIds,
    setDeployTargetNodeIds,
    deployPreview,
    setDeployPreview,
    deployPreviewLoading,
    setDeployPreviewLoading,
    rollbackStamp,
    setRollbackStamp,
    recentRollbackStamp,
    requestRollbackSelection,
  }
}
