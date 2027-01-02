import { useState } from 'react'
import { Link } from 'react-router-dom'
import { postWarperToggle } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import type { Node, WarperHealthResponse } from '@/types'
import { formatAzWarpMode, formatNodeLabel, warperSwitchOffDialog } from './utils'

interface WarperAlertsProps {
  health: WarperHealthResponse | null
  activeNode: Node | null
  loadError: string | null
  onToggled: () => void
}

export default function WarperAlerts({ health, activeNode, loadError, onToggled }: WarperAlertsProps) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const [switchingOff, setSwitchingOff] = useState(false)
  const nodeLabel = formatNodeLabel(health, activeNode)
  const azWarpActive =
    health?.installed &&
    ((health.antizapret_warp_mode && health.antizapret_warp_mode !== 'off') ||
      (health.vpn_warp_mode && health.vpn_warp_mode !== 'off'))

  function confirmSwitchOff() {
    confirm({
      ...warperSwitchOffDialog(nodeLabel),
      onConfirm: async () => {
        setSwitchingOff(true)
        try {
          const result = await postWarperToggle()
          success(result.message ?? 'AZ-WARP выключен')
          onToggled()
        } catch (err) {
          notifyError(err instanceof Error ? err.message : 'Не удалось выключить AZ-WARP')
        } finally {
          setSwitchingOff(false)
        }
      },
    })
  }

  return (
    <>
      <ConfirmDialogHost dialogProps={dialogProps} />

      {loadError && (
        <SettingsAlert variant="danger" title="Не удалось связаться с AZ-WARP">
          {loadError}
        </SettingsAlert>
      )}

      {health?.installed && health.dns_patch_orphaned && (
        <SettingsAlert variant="danger" title="AZ-WARP выключен не полностью">
          sing-box остановлен, но DNS-патч AZ-WARP остался в kresd.conf: домены из списков AZ-WARP резолвятся
          через неработающий sing-box, и клиенты получают ошибку DNS (например, Telegram не открывается). Так
          бывает, если остановить sing-box отдельно, — после перезагрузки автопатч возвращает патч.
          <div className="mt-3">
            <Button type="button" size="sm" variant="destructive" disabled={switchingOff} onClick={confirmSwitchOff}>
              Выключить полностью
            </Button>
          </div>
        </SettingsAlert>
      )}

      {health?.update_pending && (
        <SettingsAlert variant="warning" title="Обновление AZ-WARP не завершено">
          Обновление запускала старая версия AZ-WARP, поэтому sing-box, модули и таймеры ещё не
          доустановлены. Откройте <strong>Настройки → Обновление панели</strong> и запустите обновление ещё раз.
        </SettingsAlert>
      )}

      {health?.conflict_antizapret_warp && (
        <SettingsAlert variant="danger" title="Устаревший node agent на узле">
          Агент узла блокирует AZ-WARP при <strong>ANTIZAPRET_WARP=y</strong>. С AZ-WARP 1.5.0 этот запрет
          снят — обновите node agent панели на узле или отключите встроенный WARP в{' '}
          <Link to="/protocols/antizapret" className="font-medium text-primary underline-offset-4 hover:underline">
            Конфиг AntiZapret
          </Link>
          .
        </SettingsAlert>
      )}

      {azWarpActive && !health?.conflict_antizapret_warp && (
        <SettingsAlert variant="info" title="Встроенный WARP AntiZapret включён">
          AntiZapret: <strong>{formatAzWarpMode(health?.antizapret_warp_mode)}</strong>, full VPN:{' '}
          <strong>{formatAzWarpMode(health?.vpn_warp_mode)}</strong>. AZ-WARP 1.5 совместим с этими режимами —
          fake-подсеть и CIDR прописываются в обе таблицы маршрутизации. Если домены AZ-WARP не открываются,
          запустите <strong>Восстановить (resync)</strong> на вкладке «Настройки».
        </SettingsAlert>
      )}
    </>
  )
}
