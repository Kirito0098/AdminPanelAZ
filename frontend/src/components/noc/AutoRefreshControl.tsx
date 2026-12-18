import { Pause, Play, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { PercentBar } from '@/components/ui/percent-bar'
import { cn } from '@/lib/utils'

interface AutoRefreshControlProps {
  enabled: boolean
  onToggle: () => void
  intervalSec: number
  refreshing: boolean
  onManualRefresh: () => void
  onAutoRefresh?: () => void
  resetKey?: unknown
  countdown?: number
  onBecomeVisible?: () => void
}

export default function AutoRefreshControl({
  enabled,
  onToggle,
  intervalSec,
  refreshing,
  onManualRefresh,
  onAutoRefresh,
  resetKey,
  countdown,
  onBecomeVisible,
}: AutoRefreshControlProps) {
  const [ownCountdown, setOwnCountdown] = useState(intervalSec)
  const countdownRef = useRef(intervalSec)
  const onAutoRefreshRef = useRef(onAutoRefresh)
  const onBecomeVisibleRef = useRef(onBecomeVisible)

  useEffect(() => {
    onAutoRefreshRef.current = onAutoRefresh
    onBecomeVisibleRef.current = onBecomeVisible
  }, [onAutoRefresh, onBecomeVisible])

  useEffect(() => {
    void resetKey
    countdownRef.current = intervalSec
    setOwnCountdown(intervalSec)
  }, [resetKey, intervalSec])

  useEffect(() => {
    if (!enabled) return
    const onVisibility = () => {
      if (document.hidden) return
      countdownRef.current = intervalSec
      setOwnCountdown(intervalSec)
      onBecomeVisibleRef.current?.()
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [enabled, intervalSec])

  useEffect(() => {
    if (!enabled) return
    const id = window.setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return
      const previous = countdownRef.current
      const next = previous <= 1 ? intervalSec : previous - 1
      countdownRef.current = next
      setOwnCountdown(next)
      if (previous <= 1) onAutoRefreshRef.current?.()
    }, 1000)
    return () => window.clearInterval(id)
  }, [enabled, intervalSec])

  const value = countdown ?? ownCountdown

  return (
    <div className="flex flex-wrap items-center gap-2 touch-manipulation">
      <Button
        type="button"
        variant={enabled ? 'secondary' : 'outline'}
        size="sm"
        className="max-md:min-h-[44px]"
        onClick={onToggle}
        title={enabled ? 'Приостановить автообновление' : 'Включить автообновление'}
      >
        {enabled ? <Pause size={14} /> : <Play size={14} />}
        {enabled ? 'Авто' : 'Пауза'}
      </Button>
      {enabled && (
        <span className="mono relative flex h-9 min-w-[4rem] items-center justify-center overflow-hidden rounded-md border bg-muted px-3 text-xs">
          <PercentBar
            value={value}
            max={intervalSec}
            className="absolute inset-0 h-full rounded-none bg-transparent"
            barClassName="fill-primary/20 transition-all"
          />
          <span className="relative">{value}с</span>
        </span>
      )}
      <Button type="button" variant="secondary" size="sm" className="max-md:min-h-[44px]" onClick={onManualRefresh} disabled={refreshing}>
        <RefreshCw size={14} className={cn(refreshing && 'animate-spin')} />
        {refreshing ? '...' : 'Обновить'}
      </Button>
    </div>
  )
}
