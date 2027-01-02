import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { useCallback, useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getWarperLogs } from '@/api/client'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { WarperHealthResponse } from '@/types'

interface LogsTabProps {
  health: WarperHealthResponse | null
}

export default function LogsTab({ health }: LogsTabProps) {
  const { activeNode } = useNode()
  const { error: notifyError } = useNotifications()
  const [lines, setLines] = useState<string[]>([])
  const [lineCount, setLineCount] = useState('200')
  const [lineCountDraft, setLineCountDraft] = useState('200')
  const [filter, setFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const requests = useLatestRequest(activeNode?.id ?? null)

  const [auto, enable] = useState(false)
  const [last, stamp] = useState('')
  const load = useCallback(async () => {
    if (!health?.installed) {
      requests.begin()
      setLines([])
      setLoading(false)
      return
    }
    const count = Math.min(2000, Math.max(1, Number(lineCount) || 200))
    setLoading(true)
    await runLatest(requests, () => getWarperLogs(count), {
      apply: (response) => {
        setLines(response.lines ?? [])
        stamp(new Date().toLocaleTimeString('ru-RU'))
      },
      fail: (err) => {
        enable(false)
        stamp('')
        notifyError(err instanceof Error ? err.message : 'Не удалось загрузить логи')
        setLines([])
      },
      settle: () => setLoading(false),
    })
  }, [health?.installed, lineCount, notifyError, requests])

  useEffect(() => {
    void load()
  }, [load, activeNode?.id])

  useIntervalWhenVisible(load, 5000, { enabled: auto && !!health?.installed && !loading, onBecomeVisible: load })
  const filtered = filter.trim()
    ? lines.filter((line) => line.toLowerCase().includes(filter.trim().toLowerCase()))
    : lines

  const clampDraft = () => String(Math.min(2000, Math.max(1, Number(lineCountDraft) || 200)))

  const applyLineCount = () => {
    const next = clampDraft()
    setLineCountDraft(next)
    setLineCount((current) => (current === next ? current : next))
    return next === lineCount
  }

  const refresh = () => {
    if (applyLineCount()) void load()
  }

  return (
    <>
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        <Input
          className="w-full sm:w-28"
          type="number"
          min={1}
          max={2000}
          value={lineCountDraft}
          onChange={(e) => setLineCountDraft(e.target.value)}
          onBlur={applyLineCount}
          onKeyDown={(e) => {
            if (e.key === 'Enter') refresh()
          }}
          disabled={!health?.installed || loading}
        />
        <Input
          className="w-full min-w-0 sm:min-w-[200px] sm:flex-1"
          placeholder="Фильтр по тексту..."
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <Button size="sm" className="w-full sm:w-auto" disabled={!health?.installed || loading} onClick={refresh}>
          <RefreshCw className="mr-1.5 h-4 w-4" />
          Обновить
        </Button>
      </div>

      <div className="wp-live">
        <label>
          <input type="checkbox" checked={auto} onChange={(e) => enable(e.target.checked)} /> Обновлять каждые 5 с
        </label>
        <span>{last && 'Обновлено в ' + last}</span>
      </div>
      {loading && !lines.length ? (
        <div className="flex justify-center py-6">
          <Spinner />
        </div>
      ) : !health?.installed ? (
        <p className="text-sm text-muted-foreground">Логи доступны после установки AZ-WARP.</p>
      ) : (
        <pre className="max-h-56 overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed">
          {filtered.length > 0 ? filtered.join('\n') : 'Нет строк логов.'}
        </pre>
      )}
    </>
  )
}
