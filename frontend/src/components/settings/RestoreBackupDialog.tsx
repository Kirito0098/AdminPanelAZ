import { formatDateTime } from '@/lib/datetime'
import { useState } from 'react'
import { ApiError, compareRestoreCounts } from '@/api/client'
import AppDialog from '@/components/shared/AppDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNode } from '@/context/NodeContext'
import { isNodeHaReplica } from '@/lib/nodeHa'
import type { BackupEntry } from '@/types'

const PANEL_ONLY = 'panel-only'
const COUNT_ROWS = [
  ['users', 'Пользователи'],
  ['nodes', 'Узлы'],
  ['vpn_configs', 'Конфигурации VPN'],
] as const

export interface RestoreChoice {
  password?: string
  nodeId?: number
  skipNodeLayers?: boolean
}

interface Props {
  entry: BackupEntry
  /** Пароль уже введён при загрузке архива. */
  knownPassword?: string
  onClose: () => void
  onRestore: (choice: RestoreChoice) => void
}

export default function RestoreBackupDialog({ entry, knownPassword, onClose, onRestore }: Props) {
  const { nodes, syncGroups, syncGroupsLoaded, syncGroupsError, loading } = useNode()
  const has = (key: string) => entry.components.includes(key)
  // Older archives can lack the metadata sidecar. Never infer their destination.
  const unknown = !entry.components.length
  const nodeLayers = [
    ...(has('configs') ? ['Списки AntiZapret'] : []),
    ...(has('awg2') ? ['Слой AWG 2.0'] : []),
  ]
  const hasNodeLayers = unknown || nodeLayers.length > 0
  const hasPanelFiles = has('db') || has('cidr_db') || has('env')
  const hasPanelData = unknown || hasPanelFiles || has('mtls') || has('ddns')
  const checkingNodes = loading || !syncGroupsLoaded
  const targets = checkingNodes || syncGroupsError
    ? []
    : nodes.filter(
        (node) => node.node_kind !== 'proxy' && node.status !== 'offline' && !isNodeHaReplica(node.id, syncGroups),
      )
  const [target, setTarget] = useState(hasPanelData ? PANEL_ONLY : '')
  const [password, setPassword] = useState('')
  const needsPassword = Boolean(entry.encrypted) && !knownPassword
  const targetNode = targets.find((node) => String(node.id) === target)
  const panelOnly = target === PANEL_ONLY && hasPanelData
  const [counts, setCounts] = useState<Awaited<ReturnType<typeof compareRestoreCounts>> | null>(null)
  const [comparing, setComparing] = useState(false)
  const [compareError, setCompareError] = useState('')
  const archivePassword = knownPassword ?? (password.trim() || undefined)
  const canCompare = !comparing && (!needsPassword || !!archivePassword)
  const ready = canCompare && (!hasNodeLayers || panelOnly || !!targetNode)

  async function compare() {
    setComparing(true)
    setCounts(null)
    setCompareError('')
    try {
      setCounts(await compareRestoreCounts(entry.file_name, archivePassword))
    } catch (err) {
      setCompareError(err instanceof ApiError ? err.message : 'Не удалось сравнить базы')
    } finally {
      setComparing(false)
    }
  }
  const nodeEffect = panelOnly
    ? 'Без изменений'
    : targetNode
      ? 'Заменить на узле «' + targetNode.name + '»'
      : 'Выберите узел'

  function targetHint() {
    if (panelOnly) return 'Узлы не изменятся.'
    if (syncGroupsError) return 'Не удалось проверить роли HA. Обновите список узлов.'
    if (checkingNodes) return 'Проверяем доступные узлы…'
    if (targetNode) {
      if (targetNode.status === 'unknown') return 'Статус узла неизвестен. Перед восстановлением проверьте связь.'
      return 'Перед заменой сервер панели сохранит текущие данные выбранного узла отдельно.'
    }
    if (target) return 'Узел недоступен для восстановления. Выберите другую цель.'
    return 'Выберите цель восстановления. Прокси, отключённые узлы и реплики HA исключены.'
  }

  const effects = [
    ['База панели', has('db') ? 'Заменить из копии' : 'Без изменений'],
    ['База CIDR', has('cidr_db') ? 'Заменить из копии' : 'Без изменений'],
    ['Настройки .env', has('env') ? 'Восстановить с сохранением порта, домена и способа публикации' : 'Без изменений'],
    ...(has('mtls') ? [['Сертификаты mTLS', 'Добавить недостающие']] : []),
    ...(has('ddns') ? [['Настройки DDNS', 'Добавить, если отсутствуют']] : []),
    ...nodeLayers.map((layer) => [layer, nodeEffect]),
  ]

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!ready) return
    onRestore({
      password: archivePassword,
      nodeId: hasNodeLayers ? targetNode?.id : undefined,
      skipNodeLayers: hasNodeLayers && panelOnly ? true : undefined,
    })
  }

  return (
    <AppDialog
      className="bk-dialog"
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title="Восстановить из копии?"
      size="lg"
      description={
        <>
          <span className="break-all">{entry.file_name}</span>{' '}
          <span className="whitespace-nowrap">· {formatDateTime(entry.created_at)}</span>
        </>
      }
      footer={
        <>
          <Button type="button" variant="outline" onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" form="restore-backup-form" variant="destructive" disabled={!ready}>
            Восстановить и перезапустить
          </Button>
        </>
      }
    >
      <form id="restore-backup-form" className="space-y-4" onSubmit={submit}>
        {hasNodeLayers && (
          <div className="space-y-2">
            <Label htmlFor="restore-node">Куда восстановить данные VPN</Label>
            <Select value={panelOnly ? PANEL_ONLY : targetNode ? target : ''} onValueChange={setTarget}>
              <SelectTrigger id="restore-node">
                <SelectValue placeholder="Выберите узел" />
              </SelectTrigger>
              <SelectContent>
                {hasPanelData && <SelectItem value={PANEL_ONLY}>Только данные панели</SelectItem>}
                {targets.map((node) => (
                  <SelectItem key={node.id} value={String(node.id)}>
                    {node.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              {entry.node_name && <>Копия с узла «{entry.node_name}». </>}
              {targetHint()}
            </p>
          </div>
        )}
        {targetNode && (
          <SettingsAlert
            variant="danger"
            title={`${unknown ? 'Возможна необратимая замена' : 'Необратимая замена'} данных VPN на узле «${targetNode.name}»`}
          >
            {unknown
              ? 'Если в архиве есть списки AntiZapret или слой AWG 2.0, соответствующие данные узла будут заменены.'
              : <>Из архива будут восстановлены следующие данные VPN: {nodeLayers.join(', ')}.</>}{' '}
            Откат панели не вернёт заменённые данные VPN. Проверьте узел перед подтверждением.
          </SettingsAlert>
        )}
        {unknown ? (
          <SettingsAlert variant="warning" title="Состав копии неизвестен">
            Описание архива отсутствует. Проверьте содержимое копии перед восстановлением.
          </SettingsAlert>
        ) : (
          <dl className="divide-y rounded-lg border px-3 text-sm">
            {effects.map(([label, effect]) => (
              <div key={label} className="grid gap-1 py-2 sm:grid-cols-[10rem_1fr]">
                <dt className="font-medium">{label}</dt>
                <dd className="min-w-0 break-words text-muted-foreground">{effect}</dd>
              </div>
            ))}
          </dl>
        )}
        <SettingsAlert variant="warning" title="После восстановления панель перезапустится">
          <div className="space-y-2">
            {(hasPanelFiles || unknown) && (
              <p>
                В точку отката попадут только текущие версии заменяемых баз и .env.
                Если уже есть три точки, самая старая будет удалена.
              </p>
            )}
            {hasNodeLayers && !panelOnly && (
              <p>Откат панели не вернёт данные VPN. Если узел не ответит, восстановление панели продолжится.</p>
            )}
            {(has('db') || has('env') || unknown) && (
              <p>После перезапуска заново примените HTTPS портала в «Абоненты → Портал и коды».</p>
            )}
          </div>
        </SettingsAlert>
        {needsPassword && (
          <div className="space-y-2">
            <Label htmlFor="restore-password">Пароль бэкапа</Label>
            <Input
              id="restore-password"
              type="password"
              autoComplete="current-password"
              value={password}
              disabled={comparing}
              onChange={(event) => {
                setPassword(event.target.value)
                setCounts(null)
                setCompareError('')
              }}
            />
          </div>
        )}
        {(has('db') || unknown) && (
          <div className="space-y-2 text-sm" aria-live="polite">
            <Button type="button" variant="outline" disabled={!canCompare} onClick={() => void compare()}>
              {comparing ? 'Сравниваем…' : 'Сравнить с текущей базой'}
            </Button>
            {compareError && <SettingsAlert variant="warning">{compareError}</SettingsAlert>}
            {counts && (
              <table className="w-full text-right">
                <thead><tr><th className="text-left">Записи</th><th>Сейчас</th><th>В копии</th></tr></thead>
                <tbody>
                  {COUNT_ROWS.map(([key, label]) => (
                    <tr key={key}>
                      <th className="text-left font-normal">{label}</th>
                      <td>{counts.current[key] ?? '—'}</td>
                      <td>{counts.archive[key] ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
                <caption className="caption-bottom text-left text-xs text-muted-foreground">
                  Прочерк — нет данных для сравнения. Счётчики относятся к базе панели, а не к файлам узла.
                </caption>
              </table>
            )}
          </div>
        )}
      </form>
    </AppDialog>
  )
}
