import { useCallback, useEffect, useRef, useState } from 'react'
import { getBackgroundTask } from '@/api/client'
import { useNotifications } from '@/context/NotificationContext'
import { isReplicaTaskTerminal, replicaTaskWarning } from '@/components/routing/utils'
import type { ReplicaApplyTaskRef, ReplicaApplyTaskState } from '@/types'

const REPLICA_APPLY_POLL_MS = 4000

/** Опрос фоновых задач применения маршрутизации на HA-репликах. */
export function useReplicaApplyTasks() {
  const { warning: notifyWarning } = useNotifications()
  const [replicaTasks, setReplicaTasks] = useState<ReplicaApplyTaskState[]>([])
  const tasksRef = useRef<ReplicaApplyTaskState[]>([])
  const notifiedRef = useRef<Set<string>>(new Set())
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const activeRef = useRef(false)

  const stopPolling = useCallback(() => {
    activeRef.current = false
    if (timerRef.current) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  useEffect(() => stopPolling, [stopPolling])

  const commitTasks = useCallback(
    (next: ReplicaApplyTaskState[]) => {
      tasksRef.current = next
      setReplicaTasks(next)
      for (const task of next) {
        if (task.status !== 'failed' || notifiedRef.current.has(task.task_id)) continue
        notifiedRef.current.add(task.task_id)
        const warning = replicaTaskWarning(task)
        if (warning) notifyWarning(warning)
      }
    },
    [notifyWarning],
  )

  const poll = useCallback(
    async function pollOnce(): Promise<void> {
      if (!activeRef.current) return
      const pending = tasksRef.current.filter((task) => !isReplicaTaskTerminal(task.status))
      if (pending.length === 0) {
        stopPolling()
        return
      }
      const updated = await Promise.all(
        pending.map(async (task) => {
          try {
            const fetched = await getBackgroundTask(task.task_id)
            return {
              ...task,
              status: fetched.status,
              message: fetched.message,
              error: fetched.error ?? null,
            }
          } catch {
            return task
          }
        }),
      )
      if (!activeRef.current) return
      const byId = new Map(updated.map((task) => [task.task_id, task]))
      const next = tasksRef.current.map((task) => byId.get(task.task_id) ?? task)
      commitTasks(next)
      if (next.some((task) => !isReplicaTaskTerminal(task.status))) {
        timerRef.current = setTimeout(() => {
          void pollOnce()
        }, REPLICA_APPLY_POLL_MS)
      }
    },
    [commitTasks, stopPolling],
  )

  const trackReplicaTasks = useCallback(
    (refs?: ReplicaApplyTaskRef[] | null) => {
      stopPolling()
      notifiedRef.current = new Set()
      if (!refs?.length) {
        commitTasks([])
        return
      }
      const unique = new Map<string, ReplicaApplyTaskRef>()
      for (const ref of refs) {
        if (ref.task_id) unique.set(ref.task_id, ref)
      }
      const initial: ReplicaApplyTaskState[] = [...unique.values()].map((ref) => ({
        task_id: ref.task_id,
        node_id: ref.node_id ?? null,
        node_name: ref.node_name ?? null,
        status: 'queued',
        message: null,
        error: null,
      }))
      activeRef.current = true
      commitTasks(initial)
      timerRef.current = setTimeout(() => {
        void poll()
      }, REPLICA_APPLY_POLL_MS)
    },
    [commitTasks, poll, stopPolling],
  )

  return { replicaTasks, trackReplicaTasks }
}
