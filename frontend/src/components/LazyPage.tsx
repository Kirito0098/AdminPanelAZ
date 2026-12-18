import { Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import ErrorBoundary from './ErrorBoundary'
import { Button } from './ui/button'
import { Skeleton } from './ui/skeleton'

const SLOW_LOAD_TIMEOUT_MS = 8_000

export function PageLoadingSkeleton({ label = 'Загрузка страницы' }: { label?: string }) {
  return (
    <div className="space-y-6" role="status" aria-busy="true" aria-label={label}>
      <div className="space-y-2">
        <Skeleton className="h-8 w-56 max-w-full" />
        <Skeleton className="h-4 w-80 max-w-full" />
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {['kpi-1', 'kpi-2', 'kpi-3', 'kpi-4'].map((key) => (
          <Skeleton key={key} className="h-24 rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-64 w-full rounded-xl" />
    </div>
  )
}

export function PageLoadingFallback({
  label = 'Загрузка страницы',
  onRetry,
}: {
  label?: string
  onRetry: () => void
}) {
  const [slow, setSlow] = useState(false)
  const timerRef = useRef<number | undefined>(undefined)

  const scheduleTimeout = useCallback(() => {
    window.clearTimeout(timerRef.current)
    setSlow(false)
    timerRef.current = window.setTimeout(() => setSlow(true), SLOW_LOAD_TIMEOUT_MS)
  }, [])

  useEffect(() => {
    scheduleTimeout()
    return () => window.clearTimeout(timerRef.current)
  }, [scheduleTimeout])

  if (!slow) return <PageLoadingSkeleton label={label} />

  return (
    <div className="flex min-h-[40vh] flex-col items-center justify-center gap-3 px-4 text-center">
      <p className="text-base font-medium text-foreground">Страница загружается дольше обычного</p>
      <p className="max-w-md text-sm text-muted-foreground">Проверьте соединение и попробуйте ещё раз.</p>
      <Button
        type="button"
        variant="outline"
        onClick={() => {
          scheduleTimeout()
          onRetry()
        }}
      >
        Повторить
      </Button>
    </div>
  )
}

export default function LazyPage({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  return (
    <ErrorBoundary resetOn={pathname}>
      <Suspense fallback={<PageLoadingFallback onRetry={() => window.location.reload()} />}>
        {children}
      </Suspense>
    </ErrorBoundary>
  )
}
