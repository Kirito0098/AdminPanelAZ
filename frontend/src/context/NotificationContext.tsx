import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import Toast from '@/components/ui/Toast'
import { randomId } from '@/lib/randomId'

type ToastType = 'success' | 'error' | 'warning' | 'info'

export interface ToastItem {
  id: string
  type: ToastType
  message: string
  duration: number
}

interface NotificationContextValue {
  notify: (type: ToastType, message: string, duration?: number) => string
  success: (message: string) => string
  error: (message: string) => string
  warning: (message: string) => string
  info: (message: string) => string
  dismiss: (id: string) => void
}

const MAX_TOASTS = 4
const DEDUP_WINDOW_MS = 5000
const DEFAULT_DURATIONS: Record<ToastType, number> = {
  success: 4500,
  error: 10_000,
  warning: 7000,
  info: 4500,
}

interface TimerEntry {
  handle: ReturnType<typeof setTimeout> | null
  deadline: number
  remaining: number
}

const NotificationContext = createContext<NotificationContextValue | null>(null)

export function NotificationProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const timersRef = useRef<Map<string, TimerEntry>>(new Map())
  const orderRef = useRef<string[]>([])
  const recentRef = useRef<Map<string, number>>(new Map())

  const clearTimer = useCallback((id: string) => {
    const entry = timersRef.current.get(id)
    if (entry?.handle) clearTimeout(entry.handle)
    timersRef.current.delete(id)
  }, [])

  const dismiss = useCallback(
    (id: string) => {
      clearTimer(id)
      orderRef.current = orderRef.current.filter((toastId) => toastId !== id)
      setToasts((prev) => prev.filter((toast) => toast.id !== id))
    },
    [clearTimer],
  )

  const pause = useCallback((id: string) => {
    const entry = timersRef.current.get(id)
    if (!entry || entry.handle === null) return
    clearTimeout(entry.handle)
    entry.handle = null
    entry.remaining = Math.max(entry.deadline - Date.now(), 0)
  }, [])

  const resume = useCallback(
    (id: string) => {
      const entry = timersRef.current.get(id)
      if (!entry || entry.handle !== null) return
      const delay = Math.max(entry.remaining, 0)
      entry.deadline = Date.now() + delay
      entry.handle = setTimeout(() => dismiss(id), delay)
    },
    [dismiss],
  )

  const notify = useCallback(
    (type: ToastType, message: string, duration = DEFAULT_DURATIONS[type]) => {
      const now = Date.now()
      const dedupKey = `${type}:${message}`
      const lastShown = recentRef.current.get(dedupKey)
      if (lastShown !== undefined && now - lastShown < DEDUP_WINDOW_MS) return ''
      recentRef.current.set(dedupKey, now)
      if (recentRef.current.size > 64) {
        for (const [key, ts] of recentRef.current) {
          if (now - ts >= DEDUP_WINDOW_MS) recentRef.current.delete(key)
        }
        if (recentRef.current.size > 128) {
          const oldest = recentRef.current.keys().next().value
          if (oldest !== undefined) recentRef.current.delete(oldest)
        }
      }

      const id = randomId()
      const item: ToastItem = { id, type, message, duration }
      const order = orderRef.current
      order.push(id)
      const evicted: string[] = []
      while (order.length > MAX_TOASTS) {
        const stale = order.shift()
        if (stale !== undefined) evicted.push(stale)
      }
      for (const stale of evicted) clearTimer(stale)
      setToasts((prev) => {
        const kept = evicted.length > 0 ? prev.filter((toast) => !evicted.includes(toast.id)) : prev
        return [...kept, item]
      })

      const entry: TimerEntry = { handle: null, deadline: now + duration, remaining: duration }
      entry.handle = setTimeout(() => dismiss(id), duration)
      timersRef.current.set(id, entry)
      return id
    },
    [clearTimer, dismiss],
  )

  const success = useCallback((message: string) => notify('success', message), [notify])
  const error = useCallback((message: string) => notify('error', message), [notify])
  const warning = useCallback((message: string) => notify('warning', message), [notify])
  const info = useCallback((message: string) => notify('info', message), [notify])

  useEffect(
    () => () => {
      for (const entry of timersRef.current.values()) {
        if (entry.handle) clearTimeout(entry.handle)
      }
      timersRef.current.clear()
      orderRef.current = []
    },
    [],
  )

  const value = useMemo(
    () => ({ notify, success, error, warning, info, dismiss }),
    [notify, success, error, warning, info, dismiss],
  )

  return (
    <NotificationContext.Provider value={value}>
      {children}
      {/* aria-live: открытый диалог прячет от диктора всё, кроме таких областей. */}
      <div aria-live="polite" className="fixed bottom-4 right-4 z-[100] flex max-h-[min(80vh,32rem)] flex-col-reverse gap-2 overflow-hidden pointer-events-none sm:max-w-sm">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            role="presentation"
            data-toast-id={toast.id}
            className="pointer-events-auto"
            onMouseEnter={() => pause(toast.id)}
            onMouseLeave={() => resume(toast.id)}
            onFocus={() => pause(toast.id)}
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) resume(toast.id)
            }}
          >
            <Toast toast={toast} onDismiss={dismiss} />
          </div>
        ))}
      </div>
    </NotificationContext.Provider>
  )
}

export function useNotifications() {
  const ctx = useContext(NotificationContext)
  if (!ctx) throw new Error('useNotifications must be used within NotificationProvider')
  return ctx
}
