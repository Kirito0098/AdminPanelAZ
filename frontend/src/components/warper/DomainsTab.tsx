import { Check, facts, flag } from './WarpChecks'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Input } from '@/components/ui/input'
import { Search, Bot, Globe, RefreshCw, RotateCcw, Save } from 'lucide-react'
import { getWarperDomains, postWarperUpdateLists, saveWarperUserDomainsText, setWarperDomainList } from '@/api/client'
import WarperSection from './WarperSection'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import {
  resolveWarperDomainsSeedText,
  warperDomainsPayloadMatchesState,
  warperDomainsSeedKey,
  withSavedWarperDomainsText,
} from '@/lib/warperDomainsSeed'
import type { WarperDomainsResponse, WarperHealthResponse, WarperStatusResponse } from '@/types'
import { countActiveTextLines, isWarperDisabled } from './utils'

const BUILTIN_LISTS = {
  gemini: { title: 'Google Gemini', description: 'Домены сервисов Gemini' },
  chatgpt: { title: 'ChatGPT', description: 'Домены OpenAI и ChatGPT' },
} as const

interface DomainsTabProps {
  status?: WarperStatusResponse | null
  health: WarperHealthResponse | null
  /**
   * Parent-fetched /warper/domains payload.
   * `undefined` = parent still loading (wait); `null` = parent finished without data (fetch here).
   */
  initialDomains?: WarperDomainsResponse | null
  onDomainsChange?: (count: number) => void
  onDomainsPayload?: (payload: WarperDomainsResponse) => void
}

export default function DomainsTab({
  status,
  health,
  initialDomains,
  onDomainsChange,
  onDomainsPayload,
}: DomainsTabProps) {
  const { activeNode } = useNode()
  const { success, error: notifyError } = useNotifications()
  const disabled = isWarperDisabled(health)

  const [records, setRecords] = useState<WarperDomainsResponse['domains']>([])
  const [query, setQuery] = useState('')
  const [savedText, setSavedText] = useState('')
  const [draftText, setDraftText] = useState('')
  /** Список узла получен: до этого поле нельзя править — «Сохранить» заменил бы весь список. */
  const [loaded, setLoaded] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [listBusy, setListBusy] = useState<string | null>(null)
  const [listStatus, setListStatus] = useState({ gemini: false, chatgpt: false })
  const appliedInitialKeyRef = useRef<string | null>(null)
  const payloadRef = useRef<WarperDomainsResponse | null>(null)
  const draftTextRef = useRef('')
  const savedTextRef = useRef('')
  const requests = useLatestRequest(activeNode?.id ?? null)
  const saveRequests = useLatestRequest(activeNode?.id ?? null)

  draftTextRef.current = draftText
  savedTextRef.current = savedText

  useEffect(() => {
    setLoaded(false)
    setSavedText('')
    setDraftText('')
    setLoadError(null)
    setLoading(true)
    setRecords([])
    payloadRef.current = null
    appliedInitialKeyRef.current = null
  }, [activeNode?.id])

  const key = query.trim().toLowerCase().replace(/\.$/, '')
  const valid = /^[^\s/:*]+\.[^\s/:*]+$/.test(key)
  const savedRules = useMemo(
    () =>
      savedText
        .split(/\r?\n/)
        .map((line) => line.split('#', 1)[0].trim().toLowerCase().replace(/\.$/, ''))
        .filter(Boolean),
    [savedText],
  )
  const match = valid
    ? savedRules.find((rule) => rule === key || (rule.startsWith('*.') && key.endsWith(rule.slice(1))))
    : null
  const { domains } = facts(status)
  const sources = new Map<string, boolean | null>()
  if (match) sources.set('Свои домены · ' + match, true)
  if (valid)
    for (const item of records) {
      const rule = String(item.domain || item.name || '')
        .trim()
        .toLowerCase()
        .replace(/\.$/, '')
      if (item.type === 'user' || !(rule === key || (rule.startsWith('*.') && key.endsWith(rule.slice(1))))) continue
      const name =
        item.type === 'gemini'
          ? 'Google Gemini'
          : item.type === 'chatgpt'
            ? 'ChatGPT'
            : String(item.source || item.type || 'Источник неизвестен')
      sources.set(name + ' · ' + rule, flag(item.enabled ?? item.status))
    }
  const dirty = draftText !== savedText
  useUnsavedGuard(dirty)
  const domainCount = useMemo(() => countActiveTextLines(draftText), [draftText])

  const applyPayload = useCallback(
    (listsData: WarperDomainsResponse) => {
      const content = resolveWarperDomainsSeedText(listsData)
      // A refresh (parent or list toggle) must never overwrite text the admin is editing.
      const hasDraft = draftTextRef.current !== savedTextRef.current
      setRecords(listsData.domains || [])
      payloadRef.current = listsData
      setSavedText(content)
      if (!hasDraft) setDraftText(content)
      setLoaded(true)
      setListStatus({
        gemini: listsData.lists?.gemini ?? false,
        chatgpt: listsData.lists?.chatgpt ?? false,
      })
      onDomainsPayload?.(listsData)
      onDomainsChange?.(countActiveTextLines(hasDraft ? draftTextRef.current : content))
    },
    [onDomainsChange, onDomainsPayload],
  )

  const load = useCallback(async () => {
    if (!health?.installed) {
      requests.begin()
      setSavedText('')
      setDraftText('')
      setLoading(false)
      setLoadError(null)
      onDomainsChange?.(0)
      return
    }
    setLoading(true)
    setLoadError(null)
    await runLatest(requests, getWarperDomains, {
      apply: applyPayload,
      fail: (err) => setLoadError(err instanceof Error ? err.message : 'Не удалось загрузить домены'),
      settle: () => setLoading(false),
    })
  }, [applyPayload, health?.installed, onDomainsChange, requests])

  useEffect(() => {
    if (!health?.installed) {
      appliedInitialKeyRef.current = null
      void load()
      return
    }

    // Parent overview still loading — wait for seed instead of double-fetching.
    if (initialDomains === undefined) {
      appliedInitialKeyRef.current = null
      return
    }

    const seedKey = warperDomainsSeedKey(activeNode?.id, initialDomains)
    if (appliedInitialKeyRef.current === seedKey) return
    appliedInitialKeyRef.current = seedKey

    if (initialDomains) {
      if (
        warperDomainsPayloadMatchesState(initialDomains, {
          savedText: savedTextRef.current,
          draftText: draftTextRef.current,
          lists: listStatus,
        })
      ) {
        setRecords(initialDomains.domains || [])
        setLoaded(true)
        setLoadError(null)
        setLoading(false)
        return
      }
      requests.begin()
      applyPayload(initialDomains)
      setLoadError(null)
      setLoading(false)
      return
    }

    void load()
  }, [activeNode?.id, applyPayload, health?.installed, initialDomains, listStatus, load, requests])

  async function handleSave() {
    if (!dirty) return
    const savedDraft = draftText
    const isCurrent = saveRequests.begin()
    setSaving(true)
    try {
      const result = await saveWarperUserDomainsText(savedDraft)
      success(result.message ?? 'Домены сохранены')
      if (!isCurrent()) return
      setSavedText(savedDraft)
      const nextPayload = withSavedWarperDomainsText(payloadRef.current, savedDraft, listStatus)
      payloadRef.current = nextPayload
      onDomainsPayload?.(nextPayload)
      onDomainsChange?.(countActiveTextLines(savedDraft))
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось сохранить домены')
    } finally {
      setSaving(false)
    }
  }

  async function setListEnabled(name: 'gemini' | 'chatgpt', enable: boolean) {
    if (listBusy !== null || listStatus[name] === enable) return
    setListBusy(name)
    try {
      await setWarperDomainList(name, enable)
      const label = BUILTIN_LISTS[name].title
      success(`${label} ${enable ? 'включён' : 'выключен'}`)
      await load()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : `Не удалось изменить список ${name}`)
    } finally {
      setListBusy(null)
    }
  }

  async function updateBuiltinLists() {
    setListBusy('update')
    try {
      const result = await postWarperUpdateLists()
      success(result.message || 'Встроенные списки обновлены')
      await load()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось обновить встроенные списки')
    } finally {
      setListBusy(null)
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
    <div className="wp-layout wp-domains" data-warp-dirty={dirty}>
      {loadError && <LoadError title="Не удалось загрузить домены" message={loadError} onRetry={() => void load()} />}

      <div className="wp-side">
        <WarperSection title="Встроенные списки" icon={Bot}>
          <p className="mb-3 text-sm text-muted-foreground">
            Каждый список можно включить независимо от своих доменов.
          </p>
          <div className="divide-y rounded-lg border">
            {(Object.keys(BUILTIN_LISTS) as Array<keyof typeof BUILTIN_LISTS>).map((name) => {
              const enabled = listStatus[name]
              const busy = listBusy === name
              const meta = BUILTIN_LISTS[name]
              const switchDisabled = disabled || (listBusy !== null && !busy)
              return (
                <div
                  key={name}
                  className={`flex items-center justify-between gap-4 p-4 transition-colors ${
                    switchDisabled ? 'opacity-70' : 'hover:bg-muted/30'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="font-medium">{meta.title}</div>
                    <div className="text-sm text-muted-foreground">{meta.description}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    <span className="w-14 text-right text-sm tabular-nums text-muted-foreground">
                      {busy ? '…' : enabled ? 'Вкл' : 'Выкл'}
                    </span>
                    <Switch
                      checked={enabled}
                      disabled={switchDisabled}
                      aria-disabled={switchDisabled || busy}
                      aria-label={`${meta.title}: ${enabled ? 'включён' : 'выключен'}`}
                      onCheckedChange={(checked) => void setListEnabled(name, checked)}
                    />
                  </div>
                </div>
              )
            })}
          </div>
          <div className="mt-3 flex justify-end">
            <Button
              variant="outline"
              size="sm"
              disabled={disabled || listBusy !== null}
              onClick={() => void updateBuiltinLists()}
            >
              <RefreshCw className={`mr-1.5 h-4 w-4 ${listBusy === 'update' ? 'animate-spin' : ''}`} />
              Обновить списки из репозитория
            </Button>
          </div>
        </WarperSection>
        <WarperSection icon={Search} title="Проверка домена">
          <Input
            type="search"
            aria-label="Домен для проверки"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="example.com"
            disabled={!loaded}
          />
          <div className="mt-3" role="status">
            {key &&
              (!valid ? (
                'Введите домен без протокола и пути.'
              ) : (
                <>
                  {sources.size
                    ? [...sources].map(([label, value]) => <Check key={label} label={label} value={value} />)
                    : 'В доступных списках совпадений нет.'}
                  <Check label={'AZ-WARP · ' + (health?.node_name || 'текущий узел')} value={flag(health?.active)} />
                  <Check
                    label="Списки и DNS"
                    value={domains}
                    yes="Синхронизированы"
                    no="Есть отличия"
                    warn={domains === false}
                  />
                </>
              ))}
          </div>
          <p className="mt-2">
            Поиск по сохранённым доменам и маскам *. Соединение с сайтом не проверяется.
            {dirty && ' Несохранённые изменения не учитываются.'}
          </p>
        </WarperSection>
      </div>

      <WarperSection title="Пользовательские домены" icon={Globe}>
        <p className="mb-4 text-sm text-muted-foreground">
          Укажите по одному домену на строке. Комментарии начинаются с #.
        </p>

        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Badge variant="secondary">Доменов: {domainCount}</Badge>
          {dirty && <Badge variant="warning">Есть несохранённые изменения</Badge>}
          {disabled && <Badge variant="warning">Только просмотр</Badge>}
        </div>

        <Textarea
          value={draftText}
          onChange={(e) => setDraftText(e.target.value)}
          disabled={disabled || saving || !loaded}
          spellCheck={false}
          className="min-h-[20rem] resize-y font-mono text-xs leading-relaxed"
          placeholder={'# Пользовательские домены:\nexample.com\n*.cdn.example.com'}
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
    </div>
  )
}
