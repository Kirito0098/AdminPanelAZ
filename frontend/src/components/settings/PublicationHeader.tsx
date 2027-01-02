import { copyText } from '@/lib/clipboard'
import { useState } from 'react'
import { AlertTriangle, CheckCircle2, Copy, Globe, History } from 'lucide-react'
import { ApiError, getActionLogs } from '@/api/client'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { formatDateTime } from '@/lib/datetime'
import { useNotifications } from '@/context/NotificationContext'
import type { ActionLogEntry, VpnNetworkSettings } from '@/types'

const names: Record<string, string> = {
  settings_vpn_network_publish: 'Публикация панели',
  ddns_settings: 'Настройки DDNS',
  ddns_update: 'Обновление DDNS',
}

export function PublicationHistory() {
  const [open, show] = useState(false)
  const [rows, setRows] = useState<ActionLogEntry[]>()
  const [error, setError] = useState('')
  async function load() {
    show(true)
    setRows(undefined)
    setError('')
    try {
      setRows((await getActionLogs(200)).filter(entry => Object.prototype.hasOwnProperty.call(names, entry.action)))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Не удалось получить историю')
    }
  }
  return <>
    <button className="pd-log" onClick={() => void load()}><History size={16}/>История</button>
    <Dialog open={open} onOpenChange={show}><DialogContent className="pd-dialog">
      <DialogTitle>История изменений</DialogTitle>
      <DialogDescription>Публикация и DDNS среди 200 последних действий панели.</DialogDescription>
      <div className="pd-journal">{error || (!rows ? 'Загрузка…' : !rows.length ? 'Записей нет' : rows.map(row =>
        <details key={row.id}><summary>{names[row.action]} · {formatDateTime(row.created_at)}</summary>
          <p>{row.username} · {row.details || 'Нет подробностей'}</p>
        </details>))}</div>
    </DialogContent></Dialog>
  </>
}

export function PublicationStatus({ settings }: { settings: VpnNetworkSettings }) {
  const { success, error } = useNotifications()
  const mode = settings.active_publish_mode || ''
  const cert = mode.endsWith('_le') ? 'Letʼs Encrypt' : mode.endsWith('_custom') ? 'Свой сертификат'
    : mode.endsWith('_selfsigned') ? 'Самоподписанный' : mode === 'http_direct' ? 'Без HTTPS' : 'Нет данных'
  const warning = mode.endsWith('_selfsigned') || mode === 'http_direct'
  const current = settings.primary_urls[0]?.url || settings.internal_url
  const addresses = [...settings.primary_urls, { label:'На сервере', url:settings.internal_url }]
  async function copy(url: string) {
    if (await copyText(url)) success('Адрес скопирован')
    else error('Не удалось скопировать адрес')
  }
  return <>
    <div className="pd-status">
      <div className="pd-host"><Globe size={21}/><div><small>Адрес панели</small><b>{current}</b></div>
        {current && <button aria-label="Скопировать адрес" onClick={() => void copy(current)}><Copy size={16}/></button>}
      </div>
      <div><small>Публикация</small><b>{mode.startsWith('nginx') ? 'Nginx' : mode.startsWith('uvicorn') ? 'Uvicorn · HTTPS' : settings.mode_title}</b></div>
      <div><small>Сертификат</small><b>{cert}</b></div>
      {mode && <div className="pd-health" data-bad={warning}>{warning ? <AlertTriangle size={16}/> : <CheckCircle2 size={16}/>}{warning ? 'Проверьте защиту' : 'HTTPS настроен'}</div>}
    </div>
    <details className="pd-access"><summary>Адреса подключения</summary>
      {addresses.map(({label,url}) => <div key={label+url} className="pd-line">
        <span>{label}</span><b>{url}</b>
        <button aria-label={'Скопировать адрес · '+label} onClick={() => void copy(url)}><Copy size={15}/></button>
      </div>)}
      {settings.portal_domain && <p>Портал · {settings.portal_domain} · {settings.portal_ready ? 'Готов' : 'Не подтверждён'}</p>}
      {settings.bullet_points.map(point => <p key={point}>{point}</p>)}
    </details>
  </>
}
