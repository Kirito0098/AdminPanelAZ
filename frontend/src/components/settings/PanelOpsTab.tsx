import './service.css'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { checkSystemUpdates } from '@/api/client'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useBackgroundTaskState } from '@/context/ProgressContext'
import PanelRebuildCard from './PanelRebuildCard'
import PanelRestartCard from './PanelRestartCard'
import ServiceHistory from './ServiceHistory'

export default function PanelOpsTab() {
  const { isEnabled } = useFeatureModules()
  const updates = isEnabled('system_updates')
  const readonly = useHaReplicaReadonly()
  const { backgroundTaskPolling } = useBackgroundTaskState()
  const [partial, setPartial] = useState<boolean | null>()
  const [restarting, setRestarting] = useState(false)
  useEffect(() => {
    if (!updates) return
    let current = true
    checkSystemUpdates()
      .then((data) => {
        if (current) setPartial(Boolean(data.update_incomplete))
      })
      .catch(() => {
        if (current) setPartial(null)
      })
    return () => {
      current = false
    }
  }, [updates, backgroundTaskPolling])
  const disabled =
    readonly || backgroundTaskPolling || restarting || (updates && (partial === true || partial === undefined))
  return (
    <div className="st sv">
      {readonly && <small>Резервный узел · только просмотр</small>}
      {partial && (
        <div className="st-alert" role="alert">
          Установка прервана. Завершите её до перезапуска панели.
          <Link to="/settings/updates">Перейти к обновлению →</Link>
        </div>
      )}
      {partial === null && <small>Не удалось проверить состояние предыдущего обновления.</small>}
      <div className="sv-pair">
        <PanelRestartCard disabled={disabled} onRestartScheduled={() => setRestarting(true)} />
        <PanelRebuildCard disabled={disabled} />
      </div>
      <small>
        {restarting
          ? 'Перезапуск запланирован. После возобновления работы обновите страницу.'
          : 'Обе операции прервут сеанс и фоновые задачи панели. VPN-серверы продолжат работу.'}
      </small>
      <ServiceHistory revision={backgroundTaskPolling || restarting} />
    </div>
  )
}
