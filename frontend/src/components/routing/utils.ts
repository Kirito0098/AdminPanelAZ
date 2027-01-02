import { formatDateTime, formatRelative } from '@/lib/datetime'
import { pluralRu } from '@/lib/plural'

export function formatDt(value?: string | null) {
  if (!value) return '—'
  return formatDateTime(value, undefined, value)
}

export type StatusBadgeVariant = 'default' | 'secondary' | 'destructive' | 'outline' | 'success' | 'warning'

interface StatusMeta {
  label: string
  badge: StatusBadgeVariant
}

/**
 * Единый маппинг статусов задач, развёртывания и провайдеров.
 * Значения совпадают с ответами бэкенда: ok/partial/error/never для refresh,
 * queued/running/completed/failed/cancelled для задач, success/skipped для узлов.
 */
const TASK_STATUS_META: Record<string, StatusMeta> = {
  ok: { label: 'OK', badge: 'default' },
  success: { label: 'Успех', badge: 'success' },
  partial: { label: 'Частично', badge: 'warning' },
  warning: { label: 'Предупреждение', badge: 'warning' },
  queued: { label: 'В очереди', badge: 'secondary' },
  running: { label: 'Выполняется', badge: 'secondary' },
  completed: { label: 'Завершено', badge: 'success' },
  failed: { label: 'Ошибка', badge: 'destructive' },
  error: { label: 'Ошибка', badge: 'destructive' },
  cancelled: { label: 'Отменено', badge: 'outline' },
  skipped: { label: 'Пропущен', badge: 'secondary' },
  never: { label: 'Нет данных', badge: 'outline' },
}

const UNKNOWN_STATUS_META: StatusMeta = { label: 'Неизвестно', badge: 'outline' }

function statusMeta(status?: string | null): StatusMeta {
  const key = String(status ?? '').trim()
  if (!key) return { label: '—', badge: 'outline' }
  return TASK_STATUS_META[key] ?? UNKNOWN_STATUS_META
}

export function statusBadgeVariant(status?: string | null): StatusBadgeVariant {
  return statusMeta(status).badge
}

export function statusLabel(status?: string | null): string {
  return statusMeta(status).label
}

export function isPipelineRunning(task: { status: string } | null) {
  return !!task && ['queued', 'running'].includes(task.status)
}

export type PipelineStage = 1 | 2 | 3

export type IngestKind = 'providers' | 'antifilter'

export type PipelinePendingAction = {
  stage: PipelineStage
  ingestKind?: IngestKind
}

const STAGE_TASK_TYPES: Record<PipelineStage, readonly string[]> = {
  1: ['cidr_db_refresh', 'cidr_db_refresh_dry_run', 'cidr_db_snapshot', 'antifilter_refresh'],
  2: ['cidr_generate_from_db', 'cidr_estimate_from_db', 'cidr_rollback'],
  3: ['cidr_deploy'],
}

const INGEST_TASK_TYPES: Record<IngestKind, readonly string[]> = {
  providers: ['cidr_db_refresh', 'cidr_db_refresh_dry_run', 'cidr_db_snapshot'],
  antifilter: ['antifilter_refresh'],
}

export function getIngestKind(taskType: string | undefined | null): IngestKind | null {
  const normalized = String(taskType || '').trim()
  for (const [kind, types] of Object.entries(INGEST_TASK_TYPES) as [IngestKind, readonly string[]][]) {
    if (types.includes(normalized)) return kind
  }
  return null
}

export function getPipelineStage(taskType: string | undefined | null): PipelineStage | null {
  const normalized = String(taskType || '').trim()
  if (!normalized) return null
  for (const stage of [1, 2, 3] as const) {
    if (STAGE_TASK_TYPES[stage].includes(normalized)) return stage
  }
  return null
}

export function taskBelongsToStage(
  task: { task_type?: string | null } | null,
  stage: PipelineStage,
  ingestKind?: IngestKind,
): boolean {
  if (!task) return false
  if (getPipelineStage(task.task_type) !== stage) return false
  if (stage === 1 && ingestKind) {
    return getIngestKind(task.task_type) === ingestKind
  }
  return true
}

export function pendingMatchesStage(
  pending: PipelinePendingAction | null,
  stage: PipelineStage,
  ingestKind?: IngestKind,
): boolean {
  if (!pending || pending.stage !== stage) return false
  if (stage === 1 && ingestKind) return pending.ingestKind === ingestKind
  return true
}

/** Internal list key, e.g. digitalocean-ips.txt → digitalocean */
export function providerSlug(filename: string): string {
  if (filename.endsWith('-ips.txt')) return filename.slice(0, -'-ips.txt'.length)
  if (filename.endsWith('.txt')) return filename.slice(0, -4)
  return filename
}

export function providerCategoryLabel(category: string): string {
  const map: Record<string, string> = {
    cdn: 'CDN',
    cloud: 'Облако',
    hosting: 'Хостинг',
    custom: 'Свой',
  }
  return map[category] ?? category
}

export function formatCompactCount(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
  if (value >= 10_000) {
    const rounded = Math.round(value / 1000)
    return rounded >= 1000 ? '1M' : `${rounded}k`
  }
  if (value >= 1_000) return `${(value / 1000).toFixed(1).replace(/\.0$/, '')}k`
  return value.toLocaleString('ru-RU')
}

type ProviderGeoSourceProvider = 'dbip' | 'ripe'

interface ProviderGeoSourceInfo {
  provider: ProviderGeoSourceProvider
  /** Дата версии DB-IP (YYYY-MM-DD), если источник — DB-IP. */
  version: string | null
  fromSnapshot: boolean
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/

function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE_RE.test(value)) return false
  const year = Number(value.slice(0, 4))
  const month = Number(value.slice(5, 7))
  const day = Number(value.slice(8, 10))
  if (year < 1000) return false
  const date = new Date(Date.UTC(year, month - 1, day))
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  )
}

/**
 * Разбирает `source_used` провайдера: локальный `dbip:YYYY-MM-DD; ...`,
 * снимок `snapshot:dbip:YYYY-MM-DD; ...` и явный RIPE geo-источник.
 * Пустое/устаревшее поле и неизвестные источники дают null.
 */
export function parseProviderGeoSource(source?: string | null): ProviderGeoSourceInfo | null {
  if (typeof source !== 'string') return null
  let text = source.trim()
  if (!text) return null

  let fromSnapshot = false
  while (text.startsWith('snapshot:')) {
    fromSnapshot = true
    text = text.slice('snapshot:'.length).trimStart()
  }

  if (text.startsWith('dbip:')) {
    const version = text.slice('dbip:'.length).split(/[;,]/u, 1)[0].trim()
    if (!isValidIsoDate(version)) return null
    return { provider: 'dbip', version, fromSnapshot }
  }

  const tokens = text.split(/[;,]/u).map((token) => token.trim())
  if (tokens.some((token) => /^ripe-as\d+-geo$/i.test(token))) {
    return { provider: 'ripe', version: null, fromSnapshot }
  }
  return null
}

export function providerGeoSourceTitle(info: ProviderGeoSourceInfo): string {
  if (info.provider === 'dbip') {
    const snapshotNote = info.fromSnapshot ? ' · из снимка' : ''
    return (
      `DB-IP Country Lite (${info.version}): адаптированное сопоставление стран, ` +
      `зеркало sapics/ip-location-db${snapshotNote}`
    )
  }
  return 'Гео-данные RIPE Stat'
}

/** «1 провайдер», «2 провайдера», «5 провайдеров» */
export function pluralProviders(count: number): string {
  return `${count} ${pluralRu(count, ['провайдер', 'провайдера', 'провайдеров'])}`
}

/** «1 файл», «2 файла», «5 файлов» */
export function pluralFiles(count: number): string {
  return `${count} ${pluralRu(count, ['файл', 'файла', 'файлов'])}`
}

const BACKUP_STAMP_RE = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z?$/

function parseBackupDate(stamp: string, mtime?: number): Date | null {
  if (mtime != null && mtime > 0) {
    return new Date(mtime * 1000)
  }
  const match = BACKUP_STAMP_RE.exec(stamp.trim())
  if (!match) return null
  return new Date(
    Date.UTC(+match[1], +match[2] - 1, +match[3], +match[4], +match[5], +match[6]),
  )
}

export function formatBackupLabel(stamp: string, mtime?: number): string {
  const date = parseBackupDate(stamp, mtime)
  if (!date) return stamp
  return formatDateTime(date, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }, stamp)
}

export function formatBackupRelative(stamp: string, mtime?: number): string {
  const date = parseBackupDate(stamp, mtime)
  return date ? formatRelative(date) : ''
}

export function providerStatusTone(status?: string | null): 'ok' | 'warn' | 'error' | 'muted' {
  if (status === 'ok') return 'ok'
  if (status === 'partial') return 'warn'
  if (status === 'error') return 'error'
  return 'muted'
}

export function taskWarnings(task: { result?: unknown } | null | undefined): string[] {
  if (!task || typeof task.result !== 'object' || task.result === null) return []
  const raw = (task.result as { warnings?: unknown }).warnings
  if (!Array.isArray(raw)) return []
  return [...new Set(raw.map((item) => String(item ?? '').trim()).filter(Boolean))]
}

export function isReplicaTaskTerminal(status?: string | null): boolean {
  return status === 'completed' || status === 'failed'
}

export function replicaTaskWarning(task: {
  task_id?: string
  node_name?: string | null
  status?: string | null
  error?: string | null
  message?: string | null
}): string | null {
  if (task.status !== 'failed') return null
  const name = (task.node_name || '').trim() || task.task_id || '—'
  const reason = (task.error || task.message || '').trim()
  return reason
    ? `HA-реплика «${name}»: не удалось применить маршрутизацию — ${reason}`
    : `HA-реплика «${name}»: не удалось применить маршрутизацию`
}

/** Адрес хранится без знаковых побитовых преобразований, включая старшие диапазоны IPv4. */
export function parseIpv4(text: string): number | null {
  const parts = text.split('.')
  if (parts.length !== 4 || parts.some((p) => !/^(0|[1-9]\d{0,2})$/.test(p) || Number(p) > 255)) return null
  return parts.reduce((value, part) => value * 256 + Number(part), 0)
}

export function findIpv4Entries(content: string, ip: number) {
  const rows = new Set<string>()
  let incomplete = false
  for (const raw of content.split('\n')) {
    const line = raw.split('#', 1)[0].trim()
    if (!line) continue
    const [address, bits = '32', extra] = line.split('/')
    const subnet = parseIpv4(address)
    if (subnet == null || extra != null || !/^(0|[1-9]\d?)$/.test(bits) || Number(bits) > 32) {
      incomplete = true
      continue
    }
    const size = 2 ** (32 - Number(bits))
    if (Math.floor(ip / size) === Math.floor(subnet / size)) rows.add(line)
  }
  return { rows: [...rows], incomplete }
}
