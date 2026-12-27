import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'
import BackgroundTaskProgress from '@/components/ui/BackgroundTaskProgress'
import { GlobalProgressBar, InlineProgressBar } from '@/components/ui/ProgressBar'
import { useBackgroundTaskPoll, type BackgroundTaskPollOptions } from '@/hooks/useBackgroundTaskPoll'
import type { BackgroundTask } from '@/types'

interface InlineProgress {
  active: boolean
  label?: string
}

type TrackBackgroundTaskOptions = BackgroundTaskPollOptions

interface ProgressContextValue {
  startGlobal: () => void
  doneGlobal: () => void
  withInline: <T>(fn: () => Promise<T>, label?: string) => Promise<T>
  trackBackgroundTask: (taskId: string, options?: TrackBackgroundTaskOptions) => void
}

interface BackgroundTaskState {
  backgroundTask: BackgroundTask | null
  backgroundTaskPolling: boolean
}

const ProgressContext = createContext<ProgressContextValue | null>(null)
/** Отдельно от действий: состояние задачи меняется каждые 1,5 с и нужно трём экранам из трёх десятков. */
const BackgroundTaskStateContext = createContext<BackgroundTaskState | null>(null)

export function ProgressProvider({ children }: { children: React.ReactNode }) {
  const [globalActive, setGlobalActive] = useState(false)
  const [inline, setInline] = useState<InlineProgress>({ active: false })
  const globalCountRef = useRef(0)
  const { task: backgroundTask, polling: backgroundTaskPolling, startPoll } = useBackgroundTaskPoll()

  const startGlobal = useCallback(() => {
    globalCountRef.current += 1
    setGlobalActive(true)
  }, [])

  const doneGlobal = useCallback(() => {
    globalCountRef.current = Math.max(0, globalCountRef.current - 1)
    if (globalCountRef.current === 0) {
      setGlobalActive(false)
    }
  }, [])

  const withInline = useCallback(async <T,>(fn: () => Promise<T>, label?: string): Promise<T> => {
    setInline({ active: true, label })
    try {
      return await fn()
    } finally {
      setInline({ active: false })
    }
  }, [])

  const trackBackgroundTask = useCallback(
    (taskId: string, options: TrackBackgroundTaskOptions = {}) => {
      startPoll(taskId, {
        ...options,
        keepPrevious: true,
        onComplete: (task) => {
          options.onComplete?.(task)
        },
        onError: (task, message) => {
          options.onError?.(task, message)
        },
      })
    },
    [startPoll],
  )

  const value = useMemo(
    () => ({ startGlobal, doneGlobal, withInline, trackBackgroundTask }),
    [startGlobal, doneGlobal, withInline, trackBackgroundTask],
  )
  const taskState = useMemo(
    () => ({ backgroundTask, backgroundTaskPolling }),
    [backgroundTask, backgroundTaskPolling],
  )

  return (
    <ProgressContext.Provider value={value}>
      <GlobalProgressBar active={globalActive} />
      <InlineProgressBar active={inline.active} label={inline.label} />
      <BackgroundTaskProgress task={backgroundTask} />
      <BackgroundTaskStateContext.Provider value={taskState}>{children}</BackgroundTaskStateContext.Provider>
    </ProgressContext.Provider>
  )
}

export function useProgress() {
  const ctx = useContext(ProgressContext)
  if (!ctx) throw new Error('useProgress must be used within ProgressProvider')
  return ctx
}

export function useBackgroundTaskState() {
  const ctx = useContext(BackgroundTaskStateContext)
  if (!ctx) throw new Error('useBackgroundTaskState must be used within ProgressProvider')
  return ctx
}
