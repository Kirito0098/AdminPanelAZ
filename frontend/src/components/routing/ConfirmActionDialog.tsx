import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { protocolLabel } from '@/lib/vpnTypes'
import type { ConfirmAction } from './useRoutingPage'
import type { CidrDeployPreview } from '@/types'
import { formatBackupLabel } from './utils'

const confirmMeta: Record<
  Exclude<ConfirmAction, null>,
  { title: string; description: string; confirmLabel: string; destructive?: boolean; alertTitle?: string }
> = {
  'apply-doall': {
    title: 'Применить маршрутизацию?',
    description: `На активном узле будут синхронизированы провайдеры, применены правила маршрутизации и перегенерированы профили ${protocolLabel('wireguard')}. Длительная операция.`,
    confirmLabel: 'Применить маршрутизацию',
    destructive: true,
    alertTitle: 'Длительная операция',
  },
  'sync-providers': {
    title: 'Синхронизировать провайдеров?',
    description: 'Файлы CIDR будут синхронизированы с конфигурацией AntiZapret на узле.',
    confirmLabel: 'Синхронизировать',
  },
  'generate-only': {
    title: 'Собрать CIDR-файлы из БД?',
    description:
      'Списки AP-*-include-ips.txt будут сгенерированы на контроллере из локальной SQLite БД. Файлы на узел не отправляются.',
    confirmLabel: 'Сгенерировать',
  },
  'deploy-only': {
    title: 'Развернуть CIDR на узлы?',
    description:
      'Ранее собранные файлы с контроллера будут отправлены на узлы и синхронизированы с AntiZapret. Узлы не в сети будут пропущены. Правила маршрутизации не применяются — это делается после включения провайдеров.',
    confirmLabel: 'Развернуть',
  },
  'rollback-cidr': {
    title: 'Вернуть прежние списки CIDR?',
    description:
      'Файлы на контроллере будут восстановлены из выбранной резервной копии и отправлены на узлы. Операция идёт в фоне.',
    confirmLabel: 'Откатить и развернуть',
    destructive: true,
    alertTitle: 'Откат развёртывания',
  },
}

interface ConfirmActionDialogProps {
  action: ConfirmAction
  onClose: () => void
  onConfirm: () => void
  loading?: boolean
  deployPreview?: CidrDeployPreview | null
  rollbackStamp?: string | null
  rollbackMtime?: number
  activeNodeName?: string
  /** Узлы в сети, куда уйдут файлы. */
  deployNodeNames: string[]
}

export default function ConfirmActionDialog({
  action,
  onClose,
  onConfirm,
  loading,
  deployPreview,
  rollbackStamp,
  rollbackMtime,
  activeNodeName,
  deployNodeNames,
}: ConfirmActionDialogProps) {
  if (!action) return null
  const meta = confirmMeta[action]

  const description =
    action === 'deploy-only' && deployPreview
      ? `${meta.description} Предпросмотр: ${deployPreview.message}`
      : action === 'rollback-cidr' && rollbackStamp
        ? `${meta.description} Копия от ${formatBackupLabel(rollbackStamp, rollbackMtime)}.`
        : meta.description

  const targets =
    action === 'deploy-only' || action === 'rollback-cidr'
      ? deployNodeNames.join(', ') || 'нет узлов в сети'
      : action === 'generate-only'
        ? null
        : activeNodeName

  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => {
        if (!open && !loading) onClose()
      }}
      title={meta.title}
      description={
        <>
          {description}
          {targets && (
            <span className="mt-2 block">
              {action === 'deploy-only' || action === 'rollback-cidr' ? 'Узлы' : 'Узел'}: <strong>{targets}</strong>
            </span>
          )}
        </>
      }
      confirmLabel={meta.confirmLabel}
      destructive={meta.destructive}
      loading={loading}
      onConfirm={onConfirm}
      alert={
        meta.destructive
          ? {
              variant: 'warning',
              title: meta.alertTitle || 'Внимание',
              children: 'Операция может занять несколько минут. Не закрывайте вкладку до завершения.',
            }
          : undefined
      }
    />
  )
}
