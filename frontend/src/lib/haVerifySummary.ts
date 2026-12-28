import type { NodeSyncMismatch, NodeSyncVerifyResult, OpenVpnProfileCertIssue } from '@/types'
import { protocolLabel } from '@/lib/vpnTypes'

export type HaVerifyResultVariant = 'success' | 'warning'

interface HaVerifyFileEntry {
  filename: string
  title?: string
}

export interface HaVerifyFileGroup {
  label: string
  files: HaVerifyFileEntry[]
}

interface HaVerifyMismatchView {
  title: string
  details: string[]
  fileGroups?: HaVerifyFileGroup[]
  hint?: string
}

interface HaVerifyReplicaView {
  nodeName: string
  online: boolean
  ok: boolean
  summary: string
  checkedItems?: string[]
  mismatches: HaVerifyMismatchView[]
}

export interface HaVerifyResultView {
  title: string
  description: string
  variant: HaVerifyResultVariant
  groupName?: string
  domain: string
  checkedSummary: string[]
  primaryProfileIssues?: HaVerifyMismatchView[]
  replicas: HaVerifyReplicaView[]
  nextStep?: string
  /** Настройки не дошли до реплики: их можно отправить ещё раз без полной синхронизации. */
  canRetrySettings: boolean
}

const VERIFY_CHECKS = [
  'доступность узлов (online)',
  'список клиентов OpenVPN',
  `список клиентов ${protocolLabel('wireguard')}`,
  `работающие peer ${protocolLabel('wireguard')}`,
  `клиенты ${protocolLabel('amneziawg2')}`,
  `сертификаты PKI и файлы ${protocolLabel('wireguard')}`,
  'сертификаты в файлах .ovpn (не отозваны)',
  'OpenVPN перезапущен после смены сертификата сервера',
  'файлы настроек AntiZapret (config/)',
  'настройки DNS и OpenVPN, сделанные в панели, дошли до реплики',
] as const

const PROFILE_CERT_STATUS_LABELS: Record<string, string> = {
  revoked: 'отозван',
  expired: 'истёк',
  unknown_serial: 'не удалось прочитать serial',
  missing_cert: 'нет блока <cert>',
  not_in_index: 'нет в реестре PKI',
}

const FINGERPRINT_LABELS: Record<string, string> = {
  'easyrsa3/pki/ca.crt': 'Корневой сертификат CA (OpenVPN)',
  'easyrsa3/pki/crl.pem': 'Список отозванных сертификатов (CRL)',
  'easyrsa3/pki/index.txt': 'Реестр выданных сертификатов',
  'easyrsa3/pki/serial': 'Счётчик серийных номеров PKI',
  'wireguard/conf_files': `Конфигурации ${protocolLabel('wireguard')} (/etc/wireguard/*.conf)`,
  'openvpn/client_profiles': 'Файлы профилей OpenVPN (.ovpn)',
  'antizapret/config': 'Файлы настроек AntiZapret (config/)',
}

const CONFIG_FILE_TITLES: Record<string, string> = {
  'include-hosts.txt': 'Включить домены',
  'exclude-hosts.txt': 'Исключить домены',
  'include-ips.txt': 'Включить IP/CIDR',
  'exclude-ips.txt': 'Исключить IP/CIDR',
  'allow-ips.txt': 'Разрешённые IP',
  'drop-ips.txt': 'Блокировать IP',
  'forward-ips.txt': 'Перенаправлять IP',
  'include-adblock-hosts.txt': 'Adblock — включить',
  'exclude-adblock-hosts.txt': 'Adblock — исключить',
  'remove-hosts.txt': 'Удалить домены',
  'deny-ips.txt': 'Запретить входящие IP',
  'include-warp-hosts.txt': 'WARP — включить домены',
  'exclude-warp-hosts.txt': 'WARP — исключить домены',
  'deny-rpz.txt': 'RPZ — блокировка (AntiZapret)',
  'deny2-rpz.txt': 'RPZ — блокировка (полный VPN)',
  'deny3-rpz.txt': 'RPZ — блокировка (Proxy DNS)',
  'warp-rpz.txt': 'RPZ — через WARP',
  'proxy-rpz.txt': 'RPZ — через AntiZapret',
}

function formatConfigFileEntry(filename: string): HaVerifyFileEntry {
  return { filename, title: CONFIG_FILE_TITLES[filename] }
}

function categorizeConfigFileEntries(files: string[]): HaVerifyFileGroup[] {
  const providers: HaVerifyFileEntry[] = []
  const routing: HaVerifyFileEntry[] = []
  const other: HaVerifyFileEntry[] = []

  for (const filename of [...files].sort()) {
    const entry = formatConfigFileEntry(filename)
    if (filename.startsWith('AP-') || filename.startsWith('AZ-')) {
      providers.push(entry)
    } else if (CONFIG_FILE_TITLES[filename]) {
      routing.push(entry)
    } else {
      other.push(entry)
    }
  }

  const groups: HaVerifyFileGroup[] = []
  if (providers.length) {
    groups.push({ label: 'Файлы провайдеров (CIDR)', files: providers })
  }
  if (routing.length) {
    groups.push({ label: 'Списки маршрутизации', files: routing })
  }
  if (other.length) {
    groups.push({ label: 'Прочие файлы', files: other })
  }
  return groups
}

function appendFileDiffGroups(
  groups: HaVerifyFileGroup[],
  prefix: string,
  files: string[],
): void {
  const categorized = categorizeConfigFileEntries(files)
  if (categorized.length > 1) {
    for (const group of categorized) {
      groups.push({
        label: `${prefix} — ${group.label} (${group.files.length})`,
        files: group.files,
      })
    }
    return
  }
  groups.push({
    label: `${prefix} (${files.length})`,
    files: files.map(formatConfigFileEntry),
  })
}

function buildConfigFileGroups(
  changed: string[] | undefined,
  onlyPrimary: string[] | undefined,
  onlyReplica: string[] | undefined,
): HaVerifyFileGroup[] {
  const groups: HaVerifyFileGroup[] = []
  if (changed?.length) {
    appendFileDiffGroups(groups, 'Отличается содержимое', changed)
  }
  if (onlyPrimary?.length) {
    appendFileDiffGroups(groups, 'Только на основном', onlyPrimary)
  }
  if (onlyReplica?.length) {
    appendFileDiffGroups(groups, 'Только на реплике', onlyReplica)
  }
  return groups
}

function shortHash(value?: string | null): string {
  if (!value) return '—'
  if (value.length <= 12) return value
  return `${value.slice(0, 8)}…${value.slice(-4)}`
}

function setDiffDetails(mismatch: NodeSyncMismatch): string[] {
  const details: string[] = []
  if (mismatch.only_primary?.length) {
    details.push(`Есть только на основном (${mismatch.only_primary.length}): ${mismatch.only_primary.join(', ')}`)
  }
  if (mismatch.only_replica?.length) {
    details.push(`Есть только на реплике (${mismatch.only_replica.length}): ${mismatch.only_replica.join(', ')}`)
  }
  return details
}

function certIssueClients(issues: OpenVpnProfileCertIssue[] | undefined): string[] {
  return [...new Set((issues ?? []).map((issue) => issue.client_name).filter(Boolean))]
}

function certWarningText(count: number): string | null {
  if (!count) return null
  return `Предупреждение: сертификаты в .ovpn — затронуто клиентов: ${count}`
}

function formatVerifyMismatch(mismatch: NodeSyncMismatch): HaVerifyMismatchView {
  if (mismatch.kind === 'node_status') {
    return {
      title: 'Узел недоступен',
      details: [
        mismatch.detail || 'Панель не может связаться с репликой или узел помечен как offline.',
      ],
      hint: 'Откройте «Узлы» → проверьте статус, host, порт и API-ключ. После восстановления связи нажмите «Проверить» снова.',
    }
  }

  if (mismatch.kind === 'openvpn_restart_pending') {
    return {
      title: 'OpenVPN не перезапущен после смены сертификата сервера',
      details: [
        mismatch.detail ||
          'Новые CA, сертификат или ключ сервера уже на реплике, но OpenVPN работает со старыми.',
      ],
      hint: 'Клиенты с новыми профилями к реплике не подключатся. Авто-лечение или «Синхронизировать» перезапустит OpenVPN на реплике.',
    }
  }

  if (mismatch.kind === 'openvpn_clients') {
    const details: string[] = []
    if (mismatch.only_primary?.length) {
      details.push(
        `Есть только на основном (${mismatch.only_primary.length}): ${mismatch.only_primary.join(', ')}`,
      )
    }
    if (mismatch.only_replica?.length) {
      details.push(
        `Есть только на реплике (${mismatch.only_replica.length}): ${mismatch.only_replica.join(', ')}`,
      )
    }
    return {
      title: 'Разные клиенты OpenVPN',
      details: details.length ? details : ['Наборы имён клиентов на узлах не совпадают.'],
      hint: 'Создайте или удалите клиентов на основном узле и дождитесь авто-синхронизации, либо нажмите «Синхронизировать» для полного выравнивания.',
    }
  }

  if (mismatch.kind === 'openvpn_profile_certs') {
    const issues = mismatch.issues ?? []
    const clients = certIssueClients(issues)
    const details = [
      ...(clients.length ? [`Затронуто клиентов: ${clients.length}`] : []),
      ...issues.map(
        (issue) =>
          `${issue.client_name}: ${issue.filename} — сертификат ${PROFILE_CERT_STATUS_LABELS[issue.status] || issue.status}${
            issue.serial_hex ? ` (${issue.serial_hex})` : ''
          }`,
      ),
    ]
    return {
      title: 'Недействительный сертификат в .ovpn',
      details: details.length
        ? details
        : ['В профиле OpenVPN встроен отозванный или просроченный сертификат.'],
      hint: 'Это предупреждение: готовность к DNS-переключению и авто-лечение не меняются. Перевыпустите сертификат клиента или обновите .ovpn на узле.',
    }
  }

  if (mismatch.kind === 'wireguard_clients') {
    const details: string[] = []
    if (mismatch.only_primary?.length) {
      details.push(
        `Есть только на основном (${mismatch.only_primary.length}): ${mismatch.only_primary.join(', ')}`,
      )
    }
    if (mismatch.only_replica?.length) {
      details.push(
        `Есть только на реплике (${mismatch.only_replica.length}): ${mismatch.only_replica.join(', ')}`,
      )
    }
    return {
      title: `Разные клиенты ${protocolLabel('wireguard')}`,
      details: details.length ? details : ['Наборы имён peer на узлах не совпадают.'],
      hint: 'Выровняйте клиентов через основной узел или выполните полную синхронизацию HA.',
    }
  }

  if (mismatch.kind === 'wireguard_peers') {
    const details = setDiffDetails(mismatch)
    return {
      title: `Работающий ${protocolLabel('wireguard')} на реплике отличается`,
      details: details.length ? details : [`Активные peer ${protocolLabel('wireguard')} на узлах не совпадают.`],
      hint: 'Файлы могли скопироваться, но WireGuard на реплике их не применил. Проверьте службу WireGuard на реплике и нажмите «Синхронизировать».',
    }
  }

  if (mismatch.kind === 'awg2_clients') {
    const details = setDiffDetails(mismatch)
    return {
      title: `Разные клиенты ${protocolLabel('amneziawg2')}`,
      details: details.length ? details : [`Наборы клиентов ${protocolLabel('amneziawg2')} на узлах не совпадают.`],
      hint: `Проверьте ${protocolLabel('amneziawg2')} на реплике (установлен ли, применилось ли состояние) и нажмите «Синхронизировать».`,
    }
  }

  if (mismatch.kind === 'antizapret_settings' || mismatch.kind === 'host_settings') {
    return {
      title: 'Настройки AntiZapret на реплике другие',
      details: mismatch.detail ? mismatch.detail.split('; ') : [],
      hint: 'Нажмите «Повторить»: панель запишет на реплику значения основного узла и применит их.',
    }
  }

  if (mismatch.kind === 'group_domain') {
    return {
      title: 'Домен группы не применён',
      details: mismatch.detail ? mismatch.detail.split('; ') : [],
      hint: 'Нажмите «Домен»: панель запишет домен группы на все узлы и пересоздаст профили.',
    }
  }

  if (mismatch.kind === 'client_policies') {
    return {
      title: 'Разные блокировки или сроки клиентов',
      details: mismatch.detail ? [mismatch.detail] : [],
      hint: 'Панель перенесёт их с основного узла при следующей сверке. Чтобы не ждать, нажмите «Синхронизировать».',
    }
  }

  if (mismatch.kind === 'replica_change') {
    return {
      title: 'Изменение не дошло до реплики',
      details: mismatch.detail ? [mismatch.detail] : [],
      hint: 'Устраните причину на реплике и нажмите «Повторить».',
    }
  }

  if (mismatch.kind === 'fingerprint') {
    const path = mismatch.path || ''
    const label = FINGERPRINT_LABELS[path] || path || 'Файлы на диске'
    const details: string[] = []

    if (path === 'antizapret/config') {
      const fileGroups = buildConfigFileGroups(
        mismatch.changed_files,
        mismatch.only_primary,
        mismatch.only_replica,
      )
      const hasFileDetails = fileGroups.length > 0
      if (mismatch.detail) {
        details.push(mismatch.detail)
      }
      if (hasFileDetails && (mismatch.primary || mismatch.replica)) {
        details.push(
          `Хеш каталога config/: основной ${shortHash(mismatch.primary)}, реплика ${shortHash(mismatch.replica)}`,
        )
      } else if (mismatch.primary || mismatch.replica) {
        details.push(`Хеш на основном: ${shortHash(mismatch.primary)}`)
        details.push(`Хеш на реплике: ${shortHash(mismatch.replica)}`)
      }

      const hint =
        'Файлы config/ различаются — проверьте правки на основном узле или выполните синхронизацию.'
      return {
        title: 'Разное содержимое файлов',
        details,
        fileGroups: hasFileDetails ? fileGroups : undefined,
        hint,
      }
    } else if (mismatch.primary || mismatch.replica) {
      details.push(`Сравниваемый объект: ${label}`)
      details.push(`Хеш на основном: ${shortHash(mismatch.primary)}`)
      details.push(`Хеш на реплике: ${shortHash(mismatch.replica)}`)
    } else {
      details.push(`Сравниваемый объект: ${label}`)
    }

    const hint =
      path.startsWith('easyrsa3/') || path === 'wireguard/conf_files' || path === 'openvpn/client_profiles'
        ? `Скорее всего реплика отстаёт от основного — нажмите «Синхронизировать» (копирует PKI, .ovpn и ${protocolLabel('wireguard')}).`
        : 'Файлы config/ различаются — проверьте правки на основном узле или выполните синхронизацию.'
    return { title: 'Разное содержимое файлов', details, hint }
  }

  return {
    title: mismatch.kind || 'Расхождение',
    details: [mismatch.detail || 'Обнаружено отличие между основным узлом и репликой.'],
    hint: 'Выполните «Синхронизировать» или устраните отличие вручную на основном узле.',
  }
}

function formatPrimaryProfileIssues(
  issues: OpenVpnProfileCertIssue[] | undefined,
): HaVerifyMismatchView[] {
  if (!issues?.length) return []
  return [
    formatVerifyMismatch({
      kind: 'openvpn_profile_certs',
      issues,
    }),
  ]
}

export function parseHaVerifyResult(
  result: NodeSyncVerifyResult,
  groupName?: string,
  syncMode?: string,
): HaVerifyResultView {
  const certs = result.openvpn_profile_certs
  const replicaCertClients = (nodeId: number) =>
    certIssueClients(certs?.replica_issues?.[String(nodeId)])

  const replicas = (result.replicas ?? []).map((replica) => {
    const nodeName = replica.node_name || String(replica.node_id)
    const ok = replica.mismatches.length === 0
    const certWarning = certWarningText(replicaCertClients(replica.node_id).length)
    const summary = ok
      ? 'Реплика совпадает с основным узлом по всем проверкам.'
      : `Найдено отличий: ${replica.mismatches.length}.`

    return {
      nodeName,
      online: replica.online,
      ok,
      summary: ok && certWarning ? `${summary} ${certWarning}.` : summary,
      checkedItems: ok ? [...VERIFY_CHECKS] : undefined,
      mismatches: replica.mismatches.map(formatVerifyMismatch),
    }
  })

  const certWarningCount = new Set([
    ...certIssueClients(certs?.primary_issues),
    ...Object.values(certs?.replica_issues ?? {}).flatMap(certIssueClients),
  ]).size
  const certWarning = certWarningText(certWarningCount)

  const mismatchCount = replicas.reduce((sum, replica) => sum + replica.mismatches.length, 0)
  const offlineReplicas = replicas.filter((replica) => !replica.online).map((replica) => replica.nodeName)

  let nextStep: string | undefined
  const manualMode = syncMode === 'manual_full'
  const kinds = new Set(
    (result.replicas ?? []).flatMap((replica) => replica.mismatches.map((mismatch) => mismatch.kind)),
  )
  const canRetrySettings =
    kinds.has('replica_change') ||
    (!manualMode && (kinds.has('antizapret_settings') || kinds.has('host_settings')))
  if (result.ready) {
    nextStep = 'Настройте DNS: A-записи домена на IP всех узлов и health-check у провайдера (кнопка «Настройка DNS»).'
  } else if (offlineReplicas.length) {
    nextStep = `Сначала восстановите связь с ${offlineReplicas.join(', ')}, затем повторите проверку.`
  } else if (mismatchCount) {
    nextStep = manualMode
      ? 'В режиме manual_full нажмите «Синхронизировать» для выравнивания реплики с основным узлом.'
      : 'Устраните отличия на primary (авто-синхронизация) или нажмите «Синхронизировать».'
  }

  const policyNotes = (result.policy_differences ?? []).map(
    (item) =>
      `На «${item.node_name || item.node_id}» другие блокировки или сроки у клиентов: ${item.clients.join(', ')}.`,
  )

  const groupLabel = groupName ? `«${groupName}»` : `домен ${result.shared_domain}`

  const description = result.ready
    ? `Группа ${groupLabel}: основной узел и реплика совпадают. Failover по DNS можно включать.`
    : `Группа ${groupLabel}: между основным узлом и репликой есть ${mismatchCount} отличий. До переключения DNS это нужно устранить.`

  return {
    title: result.ready ? 'Готово к DNS-переключению' : 'Есть расхождения',
    description: [description, certWarning && `${certWarning}.`, ...policyNotes].filter(Boolean).join(' '),
    variant: result.ready ? 'success' : 'warning',
    groupName,
    domain: result.shared_domain,
    checkedSummary: [...VERIFY_CHECKS],
    primaryProfileIssues: formatPrimaryProfileIssues(result.openvpn_profile_certs?.primary_issues),
    replicas,
    nextStep,
    canRetrySettings,
  }
}
