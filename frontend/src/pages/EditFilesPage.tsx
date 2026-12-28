import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import {
  Ban,
  ArrowRightLeft,
  Cloud,
  CloudOff,
  FileCode,
  FileEdit,
  GitCompare,
  Globe,
  HelpCircle,
  Loader2,
  Network,
  RefreshCw,
  RotateCcw,
  Route,
  Save,
  ShieldBan,
  ShieldCheck,
  WifiOff,
  Zap,
} from 'lucide-react'
import { Navigate, useSearchParams } from 'react-router-dom'
import {
  ApiError,
  getEditFileContent,
  getEditFiles,
  saveEditFile,
  saveEditFilesBatch,
  transferEditFiles,
} from '@/api/client'
import DiffPanel from '@/components/edit-files/DiffPanel'
import TransferFilesDialog from '@/components/edit-files/TransferFilesDialog'
import { formatBytes } from '@/lib/trafficFormat'
import { editorMatchesTarget, loadEditFile, type LoadedEditFile } from '@/lib/editFileTarget'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { NodeBadge } from '@/components/NodeSelector'
import { SettingsCollapsible } from '@/components/settings/SettingsChrome'
import SettingsAlert from '@/components/settings/SettingsAlert'
import ConfirmDialog, { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { useAuth } from '@/context/AuthContext'
import { useNode } from '@/context/NodeContext'
import { pluralRu } from '@/lib/plural'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import {
  buildLightDiff,
  countDiffOps,
} from '@/lib/buildLightDiff'
import { ALL_NODES_ONLINE_PHRASE } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import type { EditFileEntry } from '@/types'

const EDITOR_TEXTAREA_CLASS =
  'min-h-[16rem] resize-y border-zinc-800 bg-zinc-950 font-mono text-sm leading-relaxed text-zinc-200 placeholder:text-zinc-500 focus-visible:ring-zinc-700 sm:min-h-[22rem] lg:min-h-[28rem]'

type FileGroup = 'hosts' | 'ips' | 'adblock' | 'warp' | 'dns'

/** custom.lua / custom2.lua / custom3.lua: сохранение перезапускает kresd, doall.sh не нужен. */
const KRESD_CUSTOM_KEYS = new Set(['kresd_custom', 'kresd_custom2', 'kresd_custom3'])

type FileMeta = {
  description: string
  hint: string
  placeholder: string
  icon: LucideIcon
  group: FileGroup
}

const FILE_META: Record<string, FileMeta> = {
  include_hosts: {
    description: 'Сайты, которые должны идти через VPN',
    hint: 'Например: youtube.com, twitter.com',
    placeholder: 'youtube.com\nexample.com\n\nОдин сайт — одна строка',
    icon: Globe,
    group: 'hosts',
  },
  exclude_hosts: {
    description: 'Сайты, которые не нужно пускать через VPN',
    hint: 'Локальные и внутренние ресурсы',
    placeholder: 'bank.local\nintranet.company.ru\n\nОдин сайт — одна строка',
    icon: Globe,
    group: 'hosts',
  },
  remove_hosts: {
    description: 'Убрать сайт из автоматически собранных списков',
    hint: 'Если сайт попал в список по ошибке',
    placeholder: 'unwanted-site.com\n\nОдин сайт — одна строка',
    icon: Globe,
    group: 'hosts',
  },
  include_ips: {
    description: 'IP-адреса, которые направлять через VPN',
    hint: 'Например: 198.51.100.0/24. К одиночному адресу панель сама добавит /32',
    placeholder: '198.51.100.0/24\n203.0.113.5/32\n\nОдин адрес или диапазон — одна строка',
    icon: Network,
    group: 'ips',
  },
  exclude_ips: {
    description: 'IP-адреса вне маршрутизации VPN',
    hint: 'Убирает только точно такую же запись; адрес внутри большей сети не исключит',
    placeholder: '192.168.0.0/24\n\nОдин адрес или диапазон — одна строка',
    icon: Network,
    group: 'ips',
  },
  allow_ips: {
    description: 'Кому разрешён доступ к серверу',
    hint: 'Белый список доверенных адресов',
    placeholder: '203.0.113.10/32\n\nОдин адрес или диапазон — одна строка',
    icon: ShieldCheck,
    group: 'ips',
  },
  drop_ips: {
    description: 'Запретить форвардинг на эти адреса через AntiZapret и полный VPN',
    hint: 'Трафик к этим IP не пойдёт через VPN — например, подсети Max, VK, Telegram',
    placeholder: '149.154.160.0/20\n\nОдин адрес или диапазон — одна строка',
    icon: ShieldBan,
    group: 'ips',
  },
  forward_ips: {
    description: 'Перенаправить трафик на эти адреса через VPN',
    hint: 'Для отдельных IP вне списков доменов',
    placeholder: '8.8.8.8/32\n1.1.1.1/32\n\nОдин адрес или диапазон — одна строка',
    icon: Zap,
    group: 'ips',
  },
  deny_ips: {
    description: 'Запретить входящие подключения с этих адресов',
    hint: 'Сканеры и нежелательные клиенты не смогут подключиться',
    placeholder: '198.51.100.0/24\n\nОдин адрес или диапазон — одна строка',
    icon: Ban,
    group: 'ips',
  },
  include_adblock_hosts: {
    description: 'Дополнительно блокировать рекламу на этих сайтах',
    hint: 'Расширяет стандартный список блокировки',
    placeholder: 'ads.example.com\ntracker.site\n\nОдин сайт — одна строка',
    icon: ShieldBan,
    group: 'adblock',
  },
  exclude_adblock_hosts: {
    description: 'Не блокировать рекламу на этих сайтах',
    hint: 'Исключения из фильтра рекламы',
    placeholder: 'my-site.com\n\nОдин сайт — одна строка',
    icon: ShieldCheck,
    group: 'adblock',
  },
  include_warp_hosts: {
    description: 'Сайты, трафик к которым выходит через встроенный WARP',
    hint: 'Для режимов WARP Domain и Custom · «.» — все сайты',
    placeholder: 'example.com\n\nОдин сайт — одна строка',
    icon: Cloud,
    group: 'warp',
  },
  exclude_warp_hosts: {
    description: 'Сайты, которые не пускать через WARP',
    hint: 'Действует на любые сайты, не только из списка WARP',
    placeholder: 'bank.example\n\nОдин сайт — одна строка',
    icon: CloudOff,
    group: 'warp',
  },
  deny_rpz: {
    description: 'Заблокировать сайты в DNS AntiZapret VPN',
    hint: 'Формат RPZ: example.com CNAME . — ответ 0.0.0.0',
    placeholder: 'example.com CNAME .\n*.example.com CNAME .',
    icon: ShieldBan,
    group: 'dns',
  },
  deny2_rpz: {
    description: 'Заблокировать сайты в DNS полного VPN',
    hint: 'Формат RPZ: example.com CNAME . — ответ 0.0.0.0',
    placeholder: 'example.com CNAME .\n*.example.com CNAME .',
    icon: ShieldBan,
    group: 'dns',
  },
  deny3_rpz: {
    description: 'Заблокировать сайты в DNS прокси (Proxy DNS)',
    hint: 'Формат RPZ: example.com CNAME . — ответ 0.0.0.0 · нужен AntiZapret-VPN с kresd@3',
    placeholder: 'example.com CNAME .\n*.example.com CNAME .',
    icon: ShieldBan,
    group: 'dns',
  },
  warp_rpz: {
    description: 'Направить сайты через WARP правилом RPZ',
    hint: 'Формат RPZ: example.com CNAME .',
    placeholder: 'example.com CNAME .\n*.example.com CNAME .',
    icon: Cloud,
    group: 'dns',
  },
  proxy_rpz: {
    description: 'Направить сайты через AntiZapret правилом RPZ',
    hint: 'Формат RPZ: example.com CNAME .',
    placeholder: 'example.com CNAME .\n*.example.com CNAME .',
    icon: Route,
    group: 'dns',
  },
  kresd_custom: {
    description: 'Свои правила Knot Resolver для AntiZapret VPN (Lua)',
    hint: 'Например, свой DNS для отдельных доменов · сохранение перезапускает kresd@1',
    placeholder: "policy.add(policy.suffix(policy.STUB({'8.8.8.8'}), {todname('example.com')}))",
    icon: FileCode,
    group: 'dns',
  },
  kresd_custom2: {
    description: 'Свои правила Knot Resolver для полного VPN (Lua)',
    hint: 'Например, свой DNS для отдельных доменов · сохранение перезапускает kresd@2',
    placeholder: "policy.add(policy.suffix(policy.STUB({'8.8.8.8'}), {todname('example.com')}))",
    icon: FileCode,
    group: 'dns',
  },
  kresd_custom3: {
    description: 'Свои правила Knot Resolver для прокси (Proxy DNS, Lua)',
    hint: 'Например, свой DNS для отдельных доменов · сохранение перезапускает kresd@3',
    placeholder: "policy.add(policy.suffix(policy.STUB({'8.8.8.8'}), {todname('example.com')}))",
    icon: FileCode,
    group: 'dns',
  },
}

const GROUP_LABELS: Record<FileGroup, string> = {
  hosts: 'Сайты',
  ips: 'IP-адреса',
  adblock: 'Блокировка рекламы',
  warp: 'WARP',
  dns: 'DNS (Knot Resolver)',
}

const DEFAULT_FILE_META: FileMeta = {
  description: 'Список настроек VPN',
  hint: 'По одной записи на строку',
  placeholder: 'Введите значения — по одному на строку',
  icon: FileEdit,
  group: 'hosts',
}

function lineCount(text: string) {
  if (!text) return 0
  return text.split('\n').length
}

function getFileMeta(key: string): FileMeta {
  return FILE_META[key] ?? DEFAULT_FILE_META
}

const PENDING_APPLY_KEY = 'adminpanelaz_edit_files_pending_apply'

/** shortcut: пометка «не применено» живёт в этом браузере, для общей нужен признак на узле. */
function readPendingApply(): number[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(PENDING_APPLY_KEY) ?? '[]')
    return Array.isArray(value) ? value.filter((id): id is number => typeof id === 'number') : []
  } catch {
    return []
  }
}

export default function EditFilesPage() {
  const { user } = useAuth()
  const { activeNode, activeNodeHa, nodes, loading: nodeLoading } = useNode()
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { startGlobal, doneGlobal, withInline, trackBackgroundTask } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const haReplicaReadonly = useHaReplicaReadonly()
  const [searchParams] = useSearchParams()

  const [files, setFiles] = useState<EditFileEntry[]>([])
  const [activeKey, setActiveKey] = useState<string | null>(null)
  const [content, setContent] = useState('')
  const [savedContent, setSavedContent] = useState('')
  const [loading, setLoading] = useState(true)
  const [fileLoading, setFileLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [confirmApply, setConfirmApply] = useState(false)
  const [pendingApplyNodes, setPendingApplyNodes] = useState<number[]>(readPendingApply)
  const [diffOpen, setDiffOpen] = useState(false)
  const [diffBaseline, setDiffBaseline] = useState<'saved' | 'disk'>('saved')
  const [diskContent, setDiskContent] = useState<string | null>(null)
  const [diskCompareLoading, setDiskCompareLoading] = useState(false)
  const [transferOpen, setTransferOpen] = useState(false)
  const [transferLoading, setTransferLoading] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [loadedFile, setLoadedFile] = useState<LoadedEditFile | null>(null)
  const [staleDraftNodeId, setStaleDraftNodeId] = useState<number | null>(null)
  const unsavedRef = useRef(false)
  const loadedFileRef = useRef<LoadedEditFile | null>(null)
  const activeTargetRef = useRef<{ key: string | null; nodeId: number | null }>({ key: null, nodeId: null })

  const activeNodeId = activeNode?.id ?? null
  activeTargetRef.current = { key: activeKey, nodeId: activeNodeId }
  const listRequests = useLatestRequest(activeNodeId)
  const fileRequests = useLatestRequest(activeNodeId)
  const editorInSync = editorMatchesTarget(loadedFile, activeKey, activeNodeId)

  const nodeOffline = activeNode?.status === 'offline'
  const nodeReadonly = nodeOffline || haReplicaReadonly
  const nodeUnknown = activeNode?.status === 'unknown'
  const isAdmin = user?.role === 'admin'
  const isHaAutoPrimary =
    activeNodeHa?.role === 'primary' && activeNodeHa.sync_mode === 'auto'
  const isHaReplica = activeNodeHa?.role === 'replica'
  const showTransferButton = isAdmin && nodes.length > 1 && !isHaReplica
  const hasUnsavedChanges = content !== savedContent
  const pendingApply = activeNodeId != null && pendingApplyNodes.includes(activeNodeId)
  useUnsavedGuard(hasUnsavedChanges)
  unsavedRef.current = hasUnsavedChanges
  loadedFileRef.current = loadedFile

  const active = files.find((f) => f.key === activeKey)
  const activeMeta = activeKey ? getFileMeta(activeKey) : null
  const activeIsKresd = activeKey != null && KRESD_CUSTOM_KEYS.has(activeKey)
  const ActiveIcon = activeMeta?.icon ?? FileEdit

  const groupedFiles = useMemo(() => {
    const groups: Record<FileGroup, EditFileEntry[]> = { hosts: [], ips: [], adblock: [], warp: [], dns: [] }
    for (const file of files) {
      const group = getFileMeta(file.key).group
      groups[group].push(file)
    }
    return groups
  }, [files])

  const stats = useMemo(() => {
    const bytes = new TextEncoder().encode(content).length
    return { lines: lineCount(content), bytes }
  }, [content])

  const diffRequested = diffOpen || confirmApply
  const liveDiff = useMemo(
    () => (diffRequested ? buildLightDiff(savedContent, content) : null),
    [diffRequested, savedContent, content],
  )
  const diskDiff = useMemo(
    () => (diffRequested && diskContent != null ? buildLightDiff(diskContent, content) : null),
    [diffRequested, diskContent, content],
  )
  const activeDiff = diffBaseline === 'disk' && diskDiff != null ? diskDiff : liveDiff
  const liveDiffCounts = useMemo(() => countDiffOps(liveDiff?.ops ?? []), [liveDiff])
  const activeDiffCounts = useMemo(() => countDiffOps(activeDiff?.ops ?? []), [activeDiff])

  const diffSummaryText = useMemo(() => {
    if (diffBaseline === 'disk' && diskContent != null) {
      if (!activeDiffCounts.added && !activeDiffCounts.removed) {
        return 'Совпадает с версией на сервере'
      }
      return `На сервере: +${activeDiffCounts.added} / −${activeDiffCounts.removed} строк`
    }
    if (!liveDiffCounts.added && !liveDiffCounts.removed) {
      return 'Изменений пока нет'
    }
    return `Добавлено ${liveDiffCounts.added}, удалено ${liveDiffCounts.removed}`
  }, [activeDiffCounts, diffBaseline, diskContent, liveDiffCounts])

  const resetDiffBaseline = useCallback(() => {
    setDiffBaseline('saved')
    setDiskContent(null)
  }, [])

  const loadFileList = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    startGlobal()
    const isCurrent = listRequests.begin()
    let ok = false
    try {
      const list = await getEditFiles()
      if (!isCurrent()) return false
      setFiles(list)
      const fileParam = searchParams.get('file')
      const validParam = fileParam && list.some((f) => f.key === fileParam) ? fileParam : null
      setActiveKey((prev) => {
        if (prev && list.some((f) => f.key === prev)) return prev
        return validParam ?? list[0]?.key ?? null
      })
      ok = true
    } catch (err) {
      if (!isCurrent()) return false
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки списка файлов'
      setLoadError(message)
      notifyError(message)
    } finally {
      if (isCurrent()) setLoading(false)
      doneGlobal()
    }
    return ok
  }, [doneGlobal, listRequests, notifyError, searchParams, startGlobal])

  const loadFileContent = useCallback(
    (key: string) => {
      setFileLoading(true)
      setFileError(null)
      let ok = false
      return loadEditFile(fileRequests, key, activeNodeId, getEditFileContent, {
        apply: (loaded, text) => {
          ok = true
          setContent(text)
          setSavedContent(text)
          setLoadedFile(loaded)
          setStaleDraftNodeId(null)
          setDiffOpen(false)
          resetDiffBaseline()
        },
        fail: (err) => {
          const message = err instanceof ApiError ? err.message : 'Ошибка чтения файла'
          setFileError(message)
          setContent('')
          setSavedContent('')
          setLoadedFile(null)
          notifyError(message)
        },
        settle: () => setFileLoading(false),
      }).then(() => ok)
    },
    [activeNodeId, fileRequests, notifyError, resetDiffBaseline],
  )

  useEffect(() => {
    if (user?.role !== 'admin' || nodeLoading) return
    loadFileList()
  }, [user?.role, nodeLoading, loadFileList, activeNode?.id])

  useEffect(() => {
    if (!activeKey) return
    const loaded = loadedFileRef.current
    const nodeId = activeNode?.id ?? null
    // Typed text belongs to the file of the node it was read from: switching the node
    // must not silently overwrite it (saving is already blocked by editorInSync).
    if (unsavedRef.current && loaded) {
      if (loaded.nodeId !== nodeId) {
        setStaleDraftNodeId(nodeId)
        setDiffOpen(false)
        resetDiffBaseline()
        return
      }
      if (loaded.key === activeKey) {
        setStaleDraftNodeId(null)
        return
      }
    }
    setStaleDraftNodeId(null)
    loadFileContent(activeKey)
  }, [activeKey, loadFileContent, activeNode?.id, resetDiffBaseline])

  const selectFile = (key: string) => {
    if (key === activeKey) return
    if (hasUnsavedChanges) {
      confirm({
        title: 'Несохранённые изменения',
        description: 'Переключить файл без сохранения? Текущие правки будут потеряны.',
        confirmLabel: 'Переключить',
        destructive: true,
        onConfirm: () => setActiveKey(key),
      })
      return
    }
    setActiveKey(key)
  }

  const handleRefresh = async () => {
    if (hasUnsavedChanges) {
      confirm({
        title: 'Несохранённые изменения',
        description: 'Обновить данные с узла? Несохранённые правки будут потеряны.',
        confirmLabel: 'Обновить',
        destructive: true,
        onConfirm: () => void refreshFromNode(),
      })
      return
    }
    void refreshFromNode()
  }

  const refreshFromNode = async () => {
    const listOk = await loadFileList()
    const contentOk = activeKey ? await loadFileContent(activeKey) : true
    if (listOk && contentOk) success('Данные обновлены')
  }

  const markPendingApply = (nodeId: number | null, pending: boolean) => {
    if (nodeId == null) return
    setPendingApplyNodes((prev) => {
      const rest = prev.filter((id) => id !== nodeId)
      const next = pending ? [...rest, nodeId] : rest
      try {
        localStorage.setItem(PENDING_APPLY_KEY, JSON.stringify(next))
      } catch {
        // Без хранилища пометка живёт до перезагрузки страницы.
      }
      return next
    })
  }

  const handleSaveOnly = async () => {
    if (!activeKey || !isAdmin || !editorInSync) return
    const saveKey = activeKey
    const saveNodeId = activeNodeId
    const saveContent = content
    const savedTitle = active?.title ?? saveKey
    setSaving(true)
    try {
      const resp = await withInline(
        () => saveEditFilesBatch({ [saveKey]: saveContent }, false),
        'Сохранение файла...',
      )
      const stillCurrent =
        activeTargetRef.current.key === saveKey && activeTargetRef.current.nodeId === saveNodeId
      if (stillCurrent) {
        setSavedContent(saveContent)
        resetDiffBaseline()
      }
      markPendingApply(saveNodeId, true)
      if (resp.warnings?.length) notifyWarning(resp.warnings.join('; '))
      if (resp.task_id) {
        trackBackgroundTask(resp.task_id, {
          onComplete: () => success('Список передан на реплики'),
          onError: (task, message) => notifyError(task?.error || task?.message || message),
        })
        success(
          `Список «${savedTitle}» сохранён, но ещё не применён. Копируется на реплики`,
        )
      } else {
        success(`Список «${savedTitle}» сохранён, но ещё не применён к VPN`)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  const handleSaveApply = async () => {
    if (!activeKey || !isAdmin || !editorInSync) return
    const saveKey = activeKey
    const saveNodeId = activeNodeId
    const saveContent = content
    const savedIsKresd = activeIsKresd
    const savedTitle = active?.title ?? saveKey
    setConfirmApply(false)
    setSaving(true)
    try {
      const resp = await withInline(
        () => saveEditFile(saveKey, saveContent),
        savedIsKresd ? 'Сохранение...' : 'Сохранение и применение...',
      )
      const stillCurrent =
        activeTargetRef.current.key === saveKey && activeTargetRef.current.nodeId === saveNodeId
      if (stillCurrent) {
        setSavedContent(saveContent)
        resetDiffBaseline()
      }
      if (!savedIsKresd) markPendingApply(saveNodeId, false)
      if (resp.task_id) {
        trackBackgroundTask(resp.task_id, {
          onComplete: () =>
            success(
              stillCurrent
                ? savedIsKresd
                  ? 'Файл DNS передан на реплики'
                  : 'Правила маршрутизации обновлены'
                : savedIsKresd
                  ? `Файл «${savedTitle}» передан на реплики`
                  : `Правила маршрутизации по файлу «${savedTitle}» обновлены`,
            ),
          onError: (task, message) => {
            if (!savedIsKresd) markPendingApply(saveNodeId, true)
            notifyError(task?.error || task?.message || message)
          },
        })
      }
      if (resp.warnings?.length) notifyWarning(resp.warnings.join('; '))
      success(
        stillCurrent
          ? savedIsKresd
            ? 'Сохранено, DNS обновлён'
            : 'Сохранено, правила применяются'
          : `Файл «${savedTitle}» сохранён`,
      )
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  const revert = () => {
    if (staleDraftNodeId != null && activeKey) {
      void loadFileContent(activeKey)
    } else {
      setContent(savedContent)
    }
    resetDiffBaseline()
    success('Изменения отменены')
  }

  const handleRevert = () =>
    confirm({
      title: 'Отменить правки?',
      description: 'Набранное пропадёт, вернётся сохранённый список.',
      confirmLabel: 'Отменить правки',
      cancelLabel: 'Продолжить правку',
      destructive: true,
      onConfirm: revert,
    })

  const handleCompareWithDisk = async () => {
    if (
      !activeKey ||
      nodeOffline ||
      fileLoading ||
      staleDraftNodeId != null ||
      !editorInSync
    )
      return
    setDiskCompareLoading(true)
    const isCurrent = fileRequests.begin()
    try {
      const result = await getEditFileContent(activeKey)
      if (!isCurrent()) return
      setDiskContent(result.content)
      setDiffBaseline('disk')
      setDiffOpen(true)
    } catch (err) {
      if (isCurrent()) notifyError(err instanceof ApiError ? err.message : 'Ошибка чтения файла с узла')
    } finally {
      setDiskCompareLoading(false)
    }
  }

  const handleTransfer = async (options: {
    fileKeys: string[]
    targetNodeIds: number[] | null
    allOnline: boolean
    runDoall: boolean
    contentOverrides: Record<string, string> | null
  }) => {
    setTransferLoading(true)
    try {
      return await withInline(
        () =>
          transferEditFiles({
            file_keys: options.fileKeys,
            target_node_ids: options.targetNodeIds,
            all_online: options.allOnline,
            run_doall: options.runDoall,
            content_overrides: options.contentOverrides,
          }),
        'Перенос файлов на узлы...',
      )
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка переноса файлов')
      throw err
    } finally {
      setTransferLoading(false)
    }
  }

  if (!isAdmin) {
    return <Navigate to="/" replace />
  }

  if (loading && files.length === 0) {
    return <Spinner label="Загрузка списков..." className="py-16" />
  }

  return (
    <div className="space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <HaReplicaBanner />
      <PageSectionHeader
        icon={FileEdit}
        title="Редактор файлов"
        docsHref={DOCS.editFiles}
        titleAddon={
          <>
            <NodeBadge name={activeNode?.name} status={activeNode?.status} />
            {hasUnsavedChanges ? (
              <Badge variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-400">
                Несохранено
              </Badge>
            ) : pendingApply ? (
              <Badge variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-400">
                Не применено
              </Badge>
            ) : null}
          </>
        }
        description={
          <>
            Списки сайтов и IP для VPN · узел{' '}
            <span className="font-medium text-foreground">{activeNode?.name ?? 'не выбран'}</span>
          </>
        }
        actions={
          <>
            {showTransferButton ? (
              <Button
                variant="outline"
                size="sm"
                className="w-full sm:w-auto"
                onClick={() => setTransferOpen(true)}
                disabled={nodeReadonly || transferLoading || files.length === 0}
              >
                <ArrowRightLeft size={15} />
                <span className="hidden sm:inline">На другие серверы</span>
                <span className="sm:hidden">На узлы</span>
              </Button>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              className="w-full sm:w-auto"
              onClick={handleRefresh}
              disabled={loading || fileLoading}
              aria-label="Обновить"
            >
              <RefreshCw size={15} className={loading || fileLoading ? 'animate-spin' : ''} />
              Обновить
            </Button>
          </>
        }
      />

      <SettingsCollapsible
        open={helpOpen}
        onOpenChange={setHelpOpen}
        title="Справка"
        description="Как править списки и что делает «Сохранить и применить»"
        icon={<HelpCircle size={16} />}
      >
        <ol className="space-y-2 text-sm text-muted-foreground">
          <li>
            <strong className="text-foreground">1.</strong> Выберите список слева — сайты, IP, рекламу, WARP или
            DNS.
          </li>
          <li>
            <strong className="text-foreground">2.</strong> Правьте по одной записи на строку, без запятых.
          </li>
          <li>
            <strong className="text-foreground">3.</strong> «Сохранить» — только запись на диск; «Сохранить и
            применить» — ещё и обновление маршрутов VPN (может занять несколько минут).
          </li>
          <li>
            <strong className="text-foreground">4.</strong> DNS-политики (Lua) применяются сразу: сохранение
            перезапускает DNS-резолвер, а если он не запустится с новым файлом, прежняя версия вернётся
            автоматически.
          </li>
        </ol>
        <p className="text-xs text-muted-foreground">
          Работа идёт на сервере «{activeNode?.name ?? 'не выбран'}». Перед правками нажмите «Обновить».
          {isHaAutoPrimary
            ? ` В группе «${activeNodeHa.group_name}» списки после сохранения копируются на резерв автоматически.`
            : null}
          {!isHaAutoPrimary && showTransferButton
            ? ` «На другие серверы» переносит списки на узлы ${ALL_NODES_ONLINE_PHRASE.toLowerCase()}.`
            : null}
        </p>
        {isHaAutoPrimary ? (
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer hover:text-foreground">HA auto — технические детали</summary>
            <p className="mt-1">
              «Сохранить» и «Сохранить и применить» реплицируют файлы на replica через config_sync.
              «Сохранить и применить» запускает doall.sh на основном узле; на реплике — при включённом
              NODE_SYNC_REPLICATE_DOALL (по умолчанию да). Кнопка копирования — запасной вариант, если
              реплика была недоступна.
            </p>
          </details>
        ) : null}
      </SettingsCollapsible>

      {nodeOffline && (
        <SettingsAlert variant="warning" title="Сервер недоступен">
          VPN-сервер не отвечает — просмотр и сохранение списков могут не работать. Проверьте связь на
          странице «Узлы».
        </SettingsAlert>
      )}

      {nodeUnknown && !nodeOffline && (
        <SettingsAlert variant="warning" title="Связь с сервером не подтверждена">
          Статус сервера неизвестен. Перед сохранением проверьте его на странице «Узлы».
        </SettingsAlert>
      )}

      {loadError && files.length === 0 ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={WifiOff}
              title="Файлы недоступны"
              description={loadError}
              action={
                <Button onClick={loadFileList} disabled={loading}>
                  Обновить
                </Button>
              }
              className="py-10"
            />
          </CardContent>
        </Card>
      ) : files.length === 0 ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={FileCode}
              title="Списки не найдены"
              description={`На узле «${activeNode?.name ?? 'не выбран'}» не найдено ни одного списка. Обновите данные — если списки не появятся, проверьте связь с сервером.`}
              action={
                <Button onClick={loadFileList} disabled={loading}>
                  Обновить
                </Button>
              }
              className="py-10"
            />
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-[240px_minmax(0,1fr)] lg:items-start">
          <aside className="hidden overflow-hidden rounded-lg border bg-card lg:block">
            <div className="border-b px-3 py-2">
              <p className="text-xs font-medium text-muted-foreground">Списки</p>
            </div>
            <div className="max-h-[min(70vh,40rem)] space-y-3 overflow-y-auto p-2">
              {(Object.keys(GROUP_LABELS) as FileGroup[]).map((group) => {
                const groupFiles = groupedFiles[group]
                if (groupFiles.length === 0) return null
                return (
                  <div key={group} className="space-y-0.5">
                    <div className="px-2 pb-1 pt-0.5">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                        {GROUP_LABELS[group]}
                      </p>
                    </div>
                    {groupFiles.map((f) => {
                      const meta = getFileMeta(f.key)
                      const Icon = meta.icon
                      const isActive = activeKey === f.key
                      const dirty = isActive && hasUnsavedChanges
                      return (
                        <button
                          key={f.key}
                          type="button"
                          onClick={() => selectFile(f.key)}
                          title={meta.description}
                          className={cn(
                            'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm transition-colors',
                            isActive
                              ? 'bg-primary text-primary-foreground'
                              : 'hover:bg-muted/70',
                          )}
                        >
                          <Icon
                            size={14}
                            className={cn('shrink-0', isActive ? 'opacity-90' : 'text-muted-foreground')}
                          />
                          <span className="min-w-0 flex-1 truncate font-medium">{f.title}</span>
                          {dirty ? (
                            <span
                              className={cn(
                                'h-1.5 w-1.5 shrink-0 rounded-full',
                                isActive ? 'bg-primary-foreground' : 'bg-amber-500',
                              )}
                              aria-label="Есть несохранённые правки"
                            />
                          ) : null}
                        </button>
                      )
                    })}
                  </div>
                )
              })}
            </div>
          </aside>

          <Card className="min-w-0 shadow-sm">
            <CardHeader className="space-y-3 border-b py-3">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 space-y-0.5">
                  <CardTitle className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                    <ActiveIcon size={16} className="shrink-0 text-muted-foreground" />
                    {active?.title ?? 'Редактор'}
                    {hasUnsavedChanges ? (
                      <Badge variant="secondary" className="text-[10px]">
                        изменено
                      </Badge>
                    ) : null}
                  </CardTitle>
                  {activeMeta ? (
                    <p className="text-xs text-muted-foreground">
                      {activeMeta.description}
                      {activeMeta.hint ? ` · ${activeMeta.hint}` : ''}
                      {active?.filename ? (
                        <>
                          {' · '}
                          <span className="font-mono">{active.filename}</span>
                        </>
                      ) : null}
                    </p>
                  ) : null}
                  {staleDraftNodeId != null ? (
                    <p className="text-xs text-amber-600 dark:text-amber-400">
                      Правки относятся к файлу другого узла — сохранение заблокировано.{' '}
                      <button
                        type="button"
                        className="underline underline-offset-2"
                        onClick={() => {
                          setStaleDraftNodeId(null)
                          if (activeKey) void loadFileContent(activeKey)
                        }}
                      >
                        Загрузить с текущего узла
                      </button>
                    </p>
                  ) : null}
                </div>
                <div className="flex flex-wrap gap-1.5 text-xs">
                  <Badge variant="outline" className="tabular-nums">
                    {stats.lines} {pluralRu(stats.lines, ['запись', 'записи', 'записей'])}
                  </Badge>
                  <Badge variant="outline" className="tabular-nums">
                    {formatBytes(stats.bytes)}
                  </Badge>
                </div>
              </div>

              <div className="lg:hidden">
                <Label className="mb-1.5 block text-xs text-muted-foreground">Список</Label>
                <Select value={activeKey ?? undefined} onValueChange={selectFile}>
                  <SelectTrigger aria-label="Список" className="h-9 w-full min-w-0">
                    <SelectValue placeholder="Выберите список" />
                  </SelectTrigger>
                  <SelectContent>
                    {(Object.keys(GROUP_LABELS) as FileGroup[]).map((group) => {
                      const groupFiles = groupedFiles[group]
                      if (groupFiles.length === 0) return null
                      return (
                        <SelectGroup key={group}>
                          <SelectLabel>{GROUP_LABELS[group]}</SelectLabel>
                          {groupFiles.map((f) => {
                            const label = f.filename ? `${f.title} — ${f.filename}` : f.title
                            return (
                              <SelectItem key={f.key} value={f.key} title={label}>
                                <span className="block truncate">{f.title}</span>
                              </SelectItem>
                            )
                          })}
                        </SelectGroup>
                      )
                    })}
                  </SelectContent>
                </Select>
              </div>
            </CardHeader>

            <CardContent className="space-y-3 p-3 sm:p-4">
              {fileLoading ? (
                <Spinner label="Загрузка списка..." className="py-16" />
              ) : fileError ? (
                <EmptyState
                  icon={WifiOff}
                  title="Не удалось загрузить список"
                  description={fileError}
                  action={
                    activeKey ? (
                      <Button variant="outline" onClick={() => loadFileContent(activeKey)}>
                        Повторить
                      </Button>
                    ) : undefined
                  }
                  className="py-10"
                />
              ) : (
                <Textarea
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  placeholder={
                    activeMeta?.placeholder ?? 'Введите значения — по одному на строку'
                  }
                  aria-label={`Содержимое списка «${active?.title ?? activeKey ?? ''}»`}
                  className={EDITOR_TEXTAREA_CLASS}
                  readOnly={nodeReadonly}
                  spellCheck={false}
                />
              )}

              {!fileLoading && !fileError && (
                <div className="space-y-2" aria-live="polite">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-8"
                      aria-expanded={diffOpen}
                      onClick={() => setDiffOpen((open) => !open)}
                    >
                      {diffOpen ? 'Скрыть отличия' : 'Показать отличия'}
                    </Button>
                    {isAdmin ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-8 gap-1.5"
                        onClick={() => void handleCompareWithDisk()}
                        disabled={
                          diskCompareLoading ||
                          nodeReadonly ||
                          staleDraftNodeId != null ||
                          !editorInSync
                        }
                        title={
                          staleDraftNodeId != null || !editorInSync
                            ? 'Сравнение недоступно, пока черновик от другого узла'
                            : undefined
                        }
                        aria-label="Сравнить с сервером"
                      >
                        {diskCompareLoading ? (
                          <Loader2 size={14} className="animate-spin" />
                        ) : (
                          <GitCompare size={14} />
                        )}
                        С сервером
                      </Button>
                    ) : null}
                    {diffOpen ? (
                      <span className="text-xs text-muted-foreground">{diffSummaryText}</span>
                    ) : null}
                  </div>
                  {diffOpen && activeDiff ? <DiffPanel ops={activeDiff.ops} mode={activeDiff.mode} /> : null}
                </div>
              )}

              {pendingApply && !activeIsKresd && !fileLoading && !fileError ? (
                <SettingsAlert variant="warning" title="Сохранено, но ещё не применено">
                  На узле есть сохранённые списки, но VPN работает по прежним. Нажмите «Применить», чтобы они начали
                  действовать.
                </SettingsAlert>
              ) : null}

              {isAdmin && !fileLoading && !fileError ? (
                <div className="flex flex-col gap-2 border-t pt-3 sm:flex-row sm:items-center sm:justify-between">
                  <p className="max-w-xl text-[11px] leading-snug text-muted-foreground">
                    {activeIsKresd ? (
                      <>
                        Сохранение сразу перезапускает DNS-резолвер; при ошибке в файле вернётся прежняя
                        версия{isHaAutoPrimary ? '; на резерв уйдёт автоматически' : ''}.
                      </>
                    ) : (
                      <>
                        <strong className="text-foreground">Сохранить</strong> — на диск без VPN.{' '}
                        <strong className="text-foreground">Применить</strong> — ещё и маршруты
                        {isHaAutoPrimary ? '; на резерв уйдёт автоматически' : ''}.
                      </>
                    )}
                  </p>
                  <div className="flex flex-wrap gap-2 sm:flex-row">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="flex-1 sm:flex-none"
                      onClick={handleRevert}
                      disabled={!hasUnsavedChanges || saving || nodeReadonly}
                      aria-label="Отменить правки"
                    >
                      <RotateCcw size={15} />
                      Отменить
                    </Button>
                    {activeIsKresd ? null : (
                      <Button
                        variant="secondary"
                        size="sm"
                        className="flex-1 sm:flex-none"
                        onClick={handleSaveOnly}
                        disabled={!hasUnsavedChanges || saving || nodeReadonly || !editorInSync}
                        title="Записать на сервер без обновления VPN"
                        aria-label="Сохранить"
                      >
                        {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}
                        Сохранить
                      </Button>
                    )}
                    <Button
                      size="sm"
                      className="w-full sm:w-auto"
                      onClick={() => setConfirmApply(true)}
                      disabled={!(hasUnsavedChanges || (pendingApply && !activeIsKresd)) || saving || nodeReadonly || !editorInSync}
                      title={activeIsKresd ? 'Записать и перезапустить DNS-резолвер' : 'Записать и обновить правила VPN'}
                    >
                      {saving ? <Loader2 size={15} className="animate-spin" /> : <Zap size={15} />}
                      {activeIsKresd
                        ? 'Сохранить и перезапустить DNS'
                        : hasUnsavedChanges || !pendingApply
                          ? 'Сохранить и применить'
                          : 'Применить'}
                    </Button>
                  </div>
                </div>
              ) : null}

            </CardContent>
          </Card>
        </div>
      )}

      <ConfirmDialog
        open={confirmApply}
        onOpenChange={(open) => {
          if (!open && !saving) setConfirmApply(false)
        }}
        title={activeIsKresd ? 'Перезапустить DNS-резолвер?' : 'Применить изменения к VPN?'}
        description={
          <>
            {activeIsKresd ? (
              <>
                Файл <strong>{active?.filename}</strong> будет записан на сервер{' '}
                <strong>{activeNode?.name ?? 'активный'}</strong>, затем перезапустится DNS-резолвер Knot
                Resolver.
              </>
            ) : (
              <>
                Список <strong>{active?.title ?? active?.filename}</strong> будет записан на сервер{' '}
                <strong>{activeNode?.name ?? 'активный'}</strong>, затем VPN обновит правила маршрутизации.
              </>
            )}
            {liveDiffCounts.added > 0 || liveDiffCounts.removed > 0 ? (
              <>
                {' '}
                Будет добавлено {liveDiffCounts.added} и удалено {liveDiffCounts.removed} записей.
              </>
            ) : null}
          </>
        }
        alert={
          activeIsKresd
            ? {
                variant: 'warning',
                title: 'DNS у клиентов прервётся на пару секунд',
                children:
                  'Если резолвер не запустится с новым файлом (например, из-за ошибки в Lua), панель вернёт прежнюю версию и покажет ошибку.',
              }
            : {
                variant: 'warning',
                title: 'Это может занять несколько минут',
                children:
                  'Во время обновления правил VPN у клиентов возможны кратковременные перебои в работе.',
              }
        }
        confirmLabel={
          saving ? 'Применение...' : activeIsKresd ? 'Сохранить и перезапустить' : 'Сохранить и применить'
        }
        destructive
        loading={saving}
        onConfirm={handleSaveApply}
        className="max-w-2xl"
      >
        {liveDiff && (liveDiffCounts.added > 0 || liveDiffCounts.removed > 0) && (
          <DiffPanel ops={liveDiff.ops} mode={liveDiff.mode} compact maxLines={20} />
        )}
      </ConfirmDialog>

      <TransferFilesDialog
        open={transferOpen}
        onOpenChange={setTransferOpen}
        sourceNode={activeNode}
        nodes={nodes}
        files={files}
        activeFileKey={activeKey}
        editorContent={content}
        hasUnsavedChanges={hasUnsavedChanges && editorInSync}
        loading={transferLoading}
        onTransfer={handleTransfer}
      />
    </div>
  )
}
