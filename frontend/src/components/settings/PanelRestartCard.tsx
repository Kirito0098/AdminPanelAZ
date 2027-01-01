import { useState } from 'react'
import { RefreshCw, Server, Clock } from 'lucide-react'
import { ApiError, restartPanel } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useNotifications } from '@/context/NotificationContext'

type Props = {
  disabled?: boolean
  compact?: boolean
  onRestartScheduled?: () => void
}

export default function PanelRestartCard({ compact = false, disabled = false, onRestartScheduled }: Props) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const [restarting, setRestarting] = useState(false)

  const handleRestart = () => {
    confirm({
      title: 'Перезапустить панель?',
      description: 'Сервис adminpanelaz будет перезапущен через systemd.',
      alert: {
        variant: 'warning',
        title: 'Сессия прервётся',
        children: 'Страница станет недоступна на несколько секунд. Активные фоновые задачи будут прерваны.',
      },
      confirmLabel: 'Перезапустить панель',
      destructive: true,
      onConfirm: async () => {
        setRestarting(true)
        try {
          const resp = await restartPanel()
          success(resp.message || 'Перезапуск панели запланирован')
          onRestartScheduled?.()
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка перезапуска панели')
        } finally {
          setRestarting(false)
        }
      },
    })
  }

  if (compact) {
    return (
      <>
        <ConfirmDialogHost dialogProps={dialogProps} />
        <Button type="button" size="sm" variant="destructive" disabled={restarting} onClick={handleRestart}>
          <RefreshCw size={14} className={restarting ? 'animate-spin' : ''} />
          {restarting ? 'Перезапуск...' : 'Перезапустить панель'}
        </Button>
      </>
    )
  }

  return (
    <section>
      <ConfirmDialogHost dialogProps={dialogProps} />
      <h2>
        <Server />
        Перезапуск службы
      </h2>
      <small>
        Применить изменения из .env или восстановить работу службы adminpanelaz. Код и интерфейс сохранятся.
      </small>
      <div className="st-foot">
        <small>
          <Clock />
          Несколько секунд
        </small>
        <Button variant="outline" disabled={disabled || restarting} onClick={handleRestart}>
          {restarting ? 'Перезапуск…' : 'Перезапустить панель'}
        </Button>
      </div>
    </section>
  )
}
