import { useCallback, useEffect, useState } from 'react'
import { Check, Download, Eye, Library, Plus, RefreshCw, Search, Trash2 } from 'lucide-react'
import {
  addWarperCatalog,
  getWarperCatalogInstalled,
  refreshWarperCatalog,
  removeWarperCatalog,
  searchWarperCatalog,
  showWarperCatalog,
  updateWarperCatalog,
} from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import WarperSection from './WarperSection'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { WarperCatalogItem, WarperCatalogShowResponse, WarperHealthResponse } from '@/types'
import { isWarperDisabled } from './utils'

interface CatalogTabProps {
  health: WarperHealthResponse | null
  onDomainsChange?: () => void
}

export default function CatalogTab({ health, onDomainsChange }: CatalogTabProps) {
  const { activeNode } = useNode()
  const { success, error: notifyError } = useNotifications()
  const disabled = isWarperDisabled(health) || Boolean(health?.update_pending)
  const { confirm, dialogProps } = useConfirmDialog()

  const [query, setQuery] = useState('')
  const [results, setResults] = useState<WarperCatalogItem[]>([])
  const [installed, setInstalled] = useState<Set<string>>(new Set())
  const [installedList, setInstalledList] = useState<{ name: string; domains_count?: number; updated_at?: string }[]>(
    [],
  )
  const [installedError, setInstalledError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [searching, setSearching] = useState(false)
  const [busyName, setBusyName] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [preview, setPreview] = useState<WarperCatalogShowResponse | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const activeNodeId = activeNode?.id ?? null
  const loadRequests = useLatestRequest(activeNodeId)
  const searchRequests = useLatestRequest(activeNodeId)
  const installedRequests = useLatestRequest(activeNodeId)
  const previewRequests = useLatestRequest(activeNodeId)

  const runSearch = useCallback(
    async (q: string) => {
      if (!health?.installed) return
      setSearchError(null)
      setSearching(true)
      await runLatest(searchRequests, () => searchWarperCatalog(q), {
        apply: (data) => setResults(data.items ?? []),
        fail: (err) => {
          setSearchError(err instanceof Error ? err.message : 'Не удалось выполнить поиск каталога')
          setResults([])
        },
        settle: () => setSearching(false),
      })
    },
    [health?.installed, notifyError, searchRequests],
  )

  const loadInstalled = useCallback(async () => {
    if (!health?.installed) {
      installedRequests.begin()
      setInstalled(new Set())
      setInstalledList([])
      setInstalledError(null)
      return
    }
    await runLatest(installedRequests, getWarperCatalogInstalled, {
      apply: (data) => {
        const items = data.items ?? []
        setInstalledList(items)
        setInstalled(new Set(items.map((item) => item.name)))
        setInstalledError(null)
      },
      fail: (err) => {
        setInstalledError(err instanceof Error ? err.message : 'Не удалось получить список каталогов')
      },
    })
  }, [health?.installed, installedRequests])

  const load = useCallback(async () => {
    if (!health?.installed) {
      loadRequests.begin()
      setLoading(false)
      return
    }
    setLoading(true)
    await runLatest(loadRequests, () => Promise.all([runSearch(''), loadInstalled()]), {
      apply: () => {},
      fail: (err) => {
        setInstalledError(err instanceof Error ? err.message : 'Не удалось получить список каталогов')
      },
      settle: () => setLoading(false),
    })
  }, [health?.installed, loadRequests, runSearch, loadInstalled])

  useEffect(() => {
    setPreview(null)
    void load()
  }, [load, activeNodeId])

  async function handlePreview(name: string) {
    setPreviewLoading(true)
    setPreview({ name, count: 0, domains: [] })
    await runLatest(previewRequests, () => showWarperCatalog(name), {
      apply: setPreview,
      fail: (err) => {
        notifyError(err instanceof Error ? err.message : 'Не удалось загрузить предпросмотр')
        setPreview(null)
      },
      settle: () => setPreviewLoading(false),
    })
  }

  function closePreview() {
    previewRequests.begin()
    setPreview(null)
    setPreviewLoading(false)
  }

  async function handleAdd(name: string) {
    setBusyName(name)
    try {
      const result = await addWarperCatalog(name)
      success(result.message ?? `Каталог «${name}» добавлен`)
      await loadInstalled()
      onDomainsChange?.()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось добавить каталог')
    } finally {
      setBusyName(null)
    }
  }

  async function handleRemove(name: string) {
    setBusyName(name)
    try {
      const result = await removeWarperCatalog(name)
      success(result.message ?? `Каталог «${name}» удалён`)
      await loadInstalled()
      onDomainsChange?.()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось удалить каталог')
    } finally {
      setBusyName(null)
    }
  }

  async function handleUpdate(name = '') {
    setBusyName(name || '__all__')
    try {
      const result = await updateWarperCatalog(name)
      success(result.message ?? (name ? `Каталог «${name}» обновлён` : 'Каталоги обновлены'))
      await loadInstalled()
      onDomainsChange?.()
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось обновить каталог')
    } finally {
      setBusyName(null)
    }
  }

  async function handleRefreshCache() {
    setRefreshing(true)
    try {
      const result = await refreshWarperCatalog()
      success(result.message ?? 'Кэш каталога обновлён')
      await runSearch(query)
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Не удалось обновить кэш')
    } finally {
      setRefreshing(false)
    }
  }

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner label="Загрузка каталога..." />
      </div>
    )
  }

  return (
    <div className="wp-layout wp-catalog">
      <WarperSection title="Установленные каталоги" icon={Library}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm text-muted-foreground">
            Готовые списки доменов из community-репозитория v2fly/domain-list-community.
          </p>
          <div className="flex gap-2">
            <Button
              variant="secondary"
              size="sm"
              disabled={disabled || busyName !== null || installedList.length === 0 || !!installedError}
              onClick={() => void handleUpdate('')}
            >
              <RefreshCw className={`mr-1.5 h-4 w-4 ${busyName === '__all__' ? 'animate-spin' : ''}`} />
              Обновить все
            </Button>
          </div>
        </div>

        {installedError ? (
          <div className="space-y-2">
            <p className="text-sm font-medium">Не удалось получить список каталогов</p>
            <p className="text-xs text-muted-foreground">{installedError}</p>
            <Button type="button" size="sm" variant="outline" onClick={() => void loadInstalled()}>
              Повторить
            </Button>
          </div>
        ) : installedList.length === 0 ? (
          <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
            Каталоги не добавлены. Найдите нужный список ниже и нажмите «Добавить».
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {installedList.map((item) => (
              <div
                key={item.name}
                className="wp-installed flex items-center gap-2 rounded-lg border bg-muted/20 py-1.5 pl-3 pr-1.5"
              >
                <span className="text-sm font-medium">{item.name}</span>
                {typeof item.domains_count === 'number' && (
                  <Badge variant="outline" className="text-xs">
                    {item.domains_count}
                  </Badge>
                )}
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7"
                  disabled={disabled || busyName !== null}
                  aria-label={'Обновить ' + item.name}
                  title="Обновить"
                  onClick={() => void handleUpdate(item.name)}
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${busyName === item.name ? 'animate-spin' : ''}`} />
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7 text-destructive hover:text-destructive"
                  disabled={disabled || busyName !== null}
                  title="Удалить"
                  aria-label={'Удалить ' + item.name}
                  onClick={() =>
                    confirm({
                      title: 'Удалить каталог «' + item.name + '»?',
                      description:
                        'На узле «' +
                        (activeNode?.name || 'текущий') +
                        '» этот список перестанет участвовать в маршрутизации AZ-WARP.',
                      destructive: true,
                      confirmLabel: 'Удалить каталог',
                      onConfirm: () => handleRemove(item.name),
                    })
                  }
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            ))}
          </div>
        )}
      </WarperSection>

      <WarperSection title="Поиск каталогов" icon={Search}>
        <form
          className="mb-4 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            void runSearch(query)
          }}
        >
          <Input
            placeholder="tiktok, netflix, telegram, openai…"
            value={query}
            disabled={!health?.installed}
            onChange={(e) => setQuery(e.target.value)}
            className="max-w-xs"
          />
          <Button type="submit" disabled={!health?.installed || searching}>
            <Search className="mr-1.5 h-4 w-4" />
            Найти
          </Button>
          <Button
            type="button"
            variant="secondary"
            disabled={disabled || refreshing}
            onClick={() => void handleRefreshCache()}
            title="Обновить кэш категорий с GitHub"
          >
            <RefreshCw className={`mr-1.5 h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
            Обновить кэш
          </Button>
        </form>

        {searching ? (
          <div className="flex justify-center py-8">
            <Spinner />
          </div>
        ) : searchError ? (
          <div className="space-y-2" role="alert">
            <p className="text-sm">{searchError}</p>
            <Button variant="outline" onClick={() => void runSearch(query)}>
              Повторить поиск
            </Button>
          </div>
        ) : results.length === 0 ? (
          <EmptyState
            icon={Library}
            title="Ничего не найдено"
            description="Измените запрос или обновите кэш категорий."
            className="py-8"
          />
        ) : (
          <div className="wp-results">
            {results.map((item) => {
              const isInstalled = installed.has(item.name) || Boolean(item.installed)
              const busy = busyName === item.name
              return (
                <div
                  key={item.name}
                  className="flex items-center justify-between gap-2 rounded-lg border bg-card/40 p-3"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="truncate text-sm font-medium">{item.name}</span>
                    {item.popular && (
                      <Badge variant="secondary" className="text-[10px]">
                        популярный
                      </Badge>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8"
                      title="Предпросмотр"
                      aria-label={'Посмотреть ' + item.name}
                      onClick={() => void handlePreview(item.name)}
                    >
                      <Eye className="h-4 w-4" />
                    </Button>
                    {isInstalled ? (
                      <Badge variant="success" className="gap-1">
                        <Check className="h-3 w-3" />
                        Добавлен
                      </Badge>
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={disabled || busyName !== null || Boolean(installedError)}
                        onClick={() => void handleAdd(item.name)}
                      >
                        {busy ? (
                          <RefreshCw className="mr-1.5 h-4 w-4 animate-spin" />
                        ) : (
                          <Plus className="mr-1.5 h-4 w-4" />
                        )}
                        Добавить
                      </Button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </WarperSection>

      <ConfirmDialogHost dialogProps={dialogProps} />
      <Dialog open={preview !== null} onOpenChange={(open) => !open && closePreview()}>
        <DialogContent className="wp-catalog-preview">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Library className="h-4 w-4 shrink-0 text-primary" />
              {preview?.name}
            </DialogTitle>
            <DialogDescription>
              {previewLoading
                ? 'Загрузка доменов…'
                : `${preview?.count ?? preview?.domains.length ?? 0} доменов в категории`}
            </DialogDescription>
          </DialogHeader>
          {previewLoading ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : (
            <div className="min-h-0 overflow-y-auto rounded-lg border bg-muted/20 p-3">
              <ul className="space-y-0.5 font-mono text-xs">
                {(preview?.domains ?? []).map((domain) => (
                  <li key={domain} className="break-all">
                    {domain}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {preview && !previewLoading && !installed.has(preview.name) && (
            <Button
              className="w-full"
              disabled={disabled || busyName !== null || Boolean(installedError)}
              onClick={() => {
                const name = preview.name
                setPreview(null)
                void handleAdd(name)
              }}
            >
              <Download className="mr-1.5 h-4 w-4" />
              Добавить «{preview.name}»
            </Button>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
