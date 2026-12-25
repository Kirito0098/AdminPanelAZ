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
  backgroundTask: BackgroundTask | null
  backgroundTaskPolling: boolean
  trackBackgroundTask: (taskId: string, options?: TrackBackgroundTaskOptions) => void
}

const ProgressContext = createContext<ProgressContextValue | null>(null)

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
    () => ({ startGlobal, doneGlobal, withInline, backgroundTask, backgroundTaskPolling, trackBackgroundTask }),
    [startGlobal, doneGlobal, withInline, backgroundTask, backgroundTaskPolling, trackBackgroundTask],
  )

  return (
    <ProgressContext.Provider value={value}>
      <GlobalProgressBar active={globalActive} />
      <InlineProgressBar active={inline.active} label={inline.label} />
      <BackgroundTaskProgress task={backgroundTask} />
      {children}
    </ProgressContext.Provider>
  )
}

export function useProgress() {
  const ctx = useContext(ProgressContext)
  if (!ctx) throw new Error('useProgress must be used within ProgressProvider')
  return ctx
}
