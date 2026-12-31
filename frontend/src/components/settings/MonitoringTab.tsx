import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Send, ArrowRight } from 'lucide-react'
import MonitorSettingsCard from './MonitorSettingsCard'
import AlertRulesCard from './AlertRulesCard'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { getAdminNotifySettings } from '@/api/client'
import type { AdminNotifySettings } from '@/types'
import './monitoring.css'

function Delivery({ rules }: { rules: boolean }) {
  const [data, setData] = useState<AdminNotifySettings | null>()
  useEffect(() => {
    let current = true
    getAdminNotifySettings()
      .then((result) => {
        if (current) setData(result)
      })
      .catch(() => {
        if (current) setData(null)
      })
    return () => {
      current = false
    }
  }, [])
  const reason =
    data === undefined
      ? 'Загрузка…'
      : !data
        ? 'Статус недоступен'
        : !data.bot_token_set
          ? 'Не задан токен бота'
          : !data.notify_enabled
            ? 'Доставка выключена'
            : !data.recipient_user_ids_all && !data.recipient_user_ids.length
              ? 'Нет получателей'
              : ''
  const items = [
    ['high_cpu', 'Процессор'],
    ['high_ram', 'Память'],
    ...(rules ? [['alert_rule', 'Дополнительные правила']] : []),
  ]
  return (
    <section>
      <h2>
        <Send />
        Уведомления в Telegram
      </h2>
      {reason ? (
        <p className="rnotify-warn">{reason}</p>
      ) : (
        items.map(([key, title]) => {
          const flag = data?.events.find((e) => e.key === key)?.enabled
          return (
            <div key={key} className="rnotify-status">
              <span>{title}</span>
              <b data-on={flag}>{flag == null ? 'Нет данных' : flag ? 'Включены' : 'Выключены'}</b>
            </div>
          )
        })
      )}
      <Link to="/telegram?tab=notify">
        Настроить Telegram <ArrowRight size={14} />
      </Link>
    </section>
  )
}
export default function MonitoringTab() {
  const { isEnabled } = useFeatureModules()
  const readonly = useHaReplicaReadonly()
  const rules = isEnabled('alert_rules')
  return (
    <div className="space-y-4">
      <MonitorSettingsCard readonly={readonly}>
        {isEnabled('telegram') && <Delivery rules={rules} />}
      </MonitorSettingsCard>
      {rules && <AlertRulesCard readonly={readonly} />}
    </div>
  )
}
