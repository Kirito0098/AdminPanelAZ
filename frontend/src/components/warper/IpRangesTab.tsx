import { Check, facts } from './WarpChecks'
import { Switch } from '@/components/ui/switch'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Network, RefreshCw, RotateCcw, Save } from 'lucide-react'
import {
  getWarperIpRanges,
  getWarperSubnets,
  saveWarperIpRangesText,
  setWarperIpExport,
  setWarperIpRouteMode,
} from '@/api/client'
import WarperSection from './WarperSection'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { WarperHealthResponse, WarperStatusResponse } from '@/types'
import AutoResolveSection from './AutoResolveSection'
import { buildIpRangesTextFromItems, countActiveTextLines, isWarperDisabled } from './utils'

const ROUTE_MODES = [
  { value: 'antizapret', label: 'Только AntiZapret' },
  { value: 'all_vpn', label: 'Весь VPN' },
  { value: 'all', label: 'Весь трафик узла' },
] as const

type RouteMode = (typeof ROUTE_MODES)[number]['value']

function isKnownRouteMode(value: string | undefined): value is RouteMode {
  return ROUTE_MODES.some((mode) => mode.value === value)
}

interface IpRangesTabProps {
  status?: WarperStatusResponse | null
  onUpdated?: () => void
  health: WarperHealthResponse | null
}

export default function IpRangesTab({ health, status, onUpdated }: IpRangesTabProps) {
  const { activeNode } = useNode()
  const { success, error: notifyError } = useNotifications()
  const { exported, applied, routes } = facts(status)
  const disabled = isWarperDisabled(health)

  const [savedText, setSavedText] = useState('')
  const [draftText, setDraftText] = useState('')
  /** Список узла получен: до этого поле нельзя править — «Сохранить» заменил бы весь список. */
  const [loaded, setLoaded] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [routeMode, setRouteMode] = useState<RouteMode | null>(null)
  const [modeError, setModeError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const requests = useLatestRequest(activeNode?.id ?? null)
  const saveRequests = useLatestRequest(activeNode?.id ?? null)

  const draftTextRef = useRef('')
  const savedTextRef = useRef('')
  draftTextRef.current = draftText
  savedTextRef.current = savedText

  const dirty = draftText !== savedText
  useUnsavedGuard(dirty)
  const rangeCount = useMemo(() => countActiveTextLines(draftText), [draftText])

  const load = useCallback(async () => {
    if (!health?.installed) {
      requests.begin()
      setSavedText('')
      setDraftText('')
      setRouteMode(null)
      setModeError(null)
      setLoading(false)
      setLoadError(null)
      return
    }
    setLoading(true)
    setLoadError(null)
    setRouteMode(null)
    setModeError(null)
    await runLatest(
      requests,
      async () => {
        const [rangesResult, subnetsResult] = await Promise.allSettled([getWarperIpRanges(), getWarperSubnets()])
        if (rangesResult.status === 'rejected') throw rangesResult.reason
        const mode = subnetsResult.status === 'fulfilled' ? subnetsResult.value.subnets?.route_mode : undefined
        const knownMode = isKnownRouteMode(mode) ? mode : null
        let modeLoadError: string | null = null
        if (subnetsResult.status === 'rejected') {
          const reason = subnetsResult.reason
          modeLoadError =
            reason instanceof Error
              ? reason.message
              : typeof reason === 'string'
                ? reason
                : 'Не удалось загрузить режим маршрутизации'
        } else if (knownMode == null) {
          modeLoadError = 'Узел не сообщил режим маршрутизации'
        }
        return { ranges: rangesResult.value, routeMode: knownMode, modeError: modeLoadError }
      },
      {
        apply: ({ ranges, routeMode: loadedRouteMode, modeError: loadedModeError }) => {
          const content = ranges.content?.trim() || buildIpRangesTextFromItems(ranges.ranges ?? [])
          // Перечитывание не должно стирать текст, который администратор сейчас правит.
          const hasDraft = draftTextRef.current !== savedTextRef.current
          setSavedText(content)
          if (!hasDraft) setDraftText(content)
          setLoaded(true)
          setRouteMode(loadedRouteMode)
          setModeError(loadedModeError)
        },
        fail: (err) => {
          const message = err instanceof Error ? err.message : 'Не удалось загрузить подсети'
          setLoadError(message)
          notifyError(message)
        },
        settle: () => setLoading(false),
      },
    )
  }, [health?.installed, notifyError, requests])

  useEffect(() => {
    setLoaded(false)
    setSavedText('')
    setDraftText('')
    setRouteMode(null)
    setModeError(null)
  }, [activeNode?.id])

  useEffect(() => {
    void load()
  }, [load, activeNode?.id, health?.installed])

  async function handleSave() {
    if (!dirty) return
    const savedDraft = draftText
    const isCurrent = saveRequests.begin()
    setSaving(true)
    try {
      const result = await saveWarperIpRangesText(savedDraft)
      onUpdated?.()
      success(result.message ?? 'Подсети сохранены')
      if (isCurrent()) setSavedText(savedDraft)
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось сохранить подсети')
    } finally {
      setSaving(false)
    }
  }

  async function handleModeApply() {
    if (routeMode == null) return
    setBusy(true)
    try {
      await setWarperIpRouteMode(routeMode)
      onUpdated?.()
      success('Режим маршрутизации подсетей обновлён')
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось применить режим')
    } finally {
      setBusy(false)
    }
  }

  async function handleExport(enable: boolean) {
    setBusy(true)
    try {
      await setWarperIpExport(enable)
      onUpdated?.()
      success(enable ? 'Экспорт в AntiZapret включён' : 'Экспорт в AntiZapret выключен')
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось изменить экспорт')
    } finally {
      setBusy(false)
    }
  }

  if (loading && !savedText) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    )
  }

  return (
    <div className="wp-layout wp-ipranges" data-warp-dirty={dirty}>
      {loadError && <LoadError title="Не удалось загрузить подсети" message={loadError} onRetry={() => void load()} />}

      <WarperSection title="IP-подсети" icon={Network}>
        <p className="mb-4 text-sm text-muted-foreground">Укажите по одному адресу IPv4 или подсети на строке.</p>

        <div className="mb-4 flex flex-wrap items-end gap-2">
          <div className="w-full min-w-0 sm:min-w-[220px] sm:flex-1">
            <label className="mb-1 block text-xs text-muted-foreground">Режим маршрутизации</label>
            <Select
              value={routeMode ?? undefined}
              onValueChange={(value) => {
                if (isKnownRouteMode(value)) setRouteMode(value)
              }}
              disabled={disabled || busy || saving || loading || routeMode == null}
            >
              <SelectTrigger aria-label="Режим маршрутов" className="w-full">
                <SelectValue placeholder={loading ? 'Загрузка…' : 'Неизвестно'} />
              </SelectTrigger>
              <SelectContent>
                {ROUTE_MODES.map((mode) => (
                  <SelectItem key={mode.value} value={mode.value}>
                    {mode.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {modeError && (
              <p className="mt-1 text-xs text-destructive" role="status">
                {modeError}
              </p>
            )}
          </div>
          <Button
            variant="secondary"
            size="sm"
            disabled={disabled || busy || saving || loading || routeMode == null}
            onClick={() => void handleModeApply()}
          >
            Применить режим
          </Button>
        </div>
        <div className="mb-4 grid gap-x-6 rounded-lg border px-3 sm:grid-cols-2">
          <Check label="Список IP" value={applied} yes="Применён" no="Есть отличия" warn={applied === false} />
          <div className="flex justify-between py-2 text-sm">
            Маршруты на узле<strong>{routes}</strong>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t py-2 text-sm sm:col-span-2">
            Экспорт в AntiZapret
            {exported === null ? (
              <div className="flex gap-2">
                {' '}
                <Button
                  variant="outline"
                  size="sm"
                  disabled={disabled || busy || saving}
                  onClick={() => void handleExport(true)}
                >
                  Экспорт в AZ
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={disabled || busy || saving}
                  onClick={() => void handleExport(false)}
                >
                  Выкл. экспорт
                </Button>
              </div>
            ) : (
              <Switch
                aria-label="Экспорт в AntiZapret"
                checked={exported}
                disabled={disabled || busy || saving}
                onCheckedChange={(v) => void handleExport(v)}
              />
            )}
          </div>{' '}
        </div>

        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Badge variant="secondary">Подсетей: {rangeCount}</Badge>
          {dirty && <Badge variant="warning">Есть несохранённые изменения</Badge>}
          {disabled && <Badge variant="warning">Только просмотр</Badge>}
        </div>

        <Textarea
          value={draftText}
          onChange={(e) => setDraftText(e.target.value)}
          disabled={disabled || saving || !loaded}
          spellCheck={false}
          className="min-h-[16rem] resize-y font-mono text-xs leading-relaxed"
          placeholder={'# IP-подсети\n91.108.4.0/22\n2001:db8::/32'}
        />

        <div className="mt-4 flex flex-wrap gap-2">
          <Button disabled={disabled || saving || !loaded || !dirty} onClick={() => void handleSave()}>
            <Save className="mr-1.5 h-4 w-4" />
            {saving ? 'Сохранение…' : 'Сохранить'}
          </Button>
          <Button variant="outline" disabled={disabled || saving || !dirty} onClick={() => setDraftText(savedText)}>
            <RotateCcw className="mr-1.5 h-4 w-4" />
            Сбросить
          </Button>
          <Button variant="secondary" size="sm" disabled={loading || saving} onClick={() => void load()}>
            <RefreshCw className="mr-1.5 h-4 w-4" />
            Обновить
          </Button>
        </div>
      </WarperSection>

      <AutoResolveSection health={health} onRangesChanged={() => void load()} />
    </div>
  )
}
