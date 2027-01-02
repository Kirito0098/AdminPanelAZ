import type { Awg2HealthResponse, BackupEntry } from '@/types'
import { formatDateTime } from '@/lib/datetime'
import { useEffect, useState } from 'react'
import { Download, Loader2 } from 'lucide-react'
import { ApiError, getBackups, downloadAwg2Backup } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { parseContentDispositionFilename } from '@/lib/profileDownloadName'
import { triggerFileDownload } from '@/lib/triggerFileDownload'

export default function BackupTab({ health }: { health: Awg2HealthResponse | null }) {
  const [latest, setLatest] = useState<BackupEntry | null>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    getBackups()
      .then((rows) => {
        if (live)
          setLatest(
            rows
              .filter(
                (row) =>
                  row.components.includes('awg2') && health?.node_id != null && row.restore_node_id === health.node_id,
              )
              .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0] ?? null,
          )
      })
      .catch(() => {
        if (live) setFailed(true)
      })
    return () => {
      live = false
    }
  }, [health?.node_id])
  const { success, error: notifyError } = useNotifications()
  const { withInline } = useProgress()
  const [downloading, setDownloading] = useState(false)

  const handleDownload = async () => {
    setDownloading(true)
    try {
      await withInline(async () => {
        const response = await downloadAwg2Backup()
        const blob = await response.blob()
        const filename =
          parseContentDispositionFilename(response.headers.get('Content-Disposition')) || 'az-awg2-backup.tar.gz'
        triggerFileDownload(blob, filename)
      }, 'Скачивание AWG2 бэкапа...')
      success('Бэкап AWG 2.0 скачан')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка скачивания бэкапа AWG 2.0')
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="aw-panels space-y-4">
      <div className="aw-nets">
        <section className="aw-box">
          <header>
            <h2>
              <Download />
              Резервная копия AWG 2.0
            </h2>
          </header>
          <p>В архив войдут клиенты, конфигурация AmneziaWG и служебные файлы AWG 2.0 активного узла.</p>
          <p>OpenVPN, системные переменные и настройки панели сохраняются отдельно.</p>
          <Button className="mt-4" onClick={() => void handleDownload()} disabled={downloading}>
            {downloading ? <Loader2 className="animate-spin" /> : <Download />}Скачать архив
          </Button>
        </section>
        <section className="aw-box">
          <header>
            <h2>Восстановление</h2>
          </header>
          <p>
            Для восстановления выберите полную копию панели с компонентом AWG 2.0. Отдельный архив предназначен для
            переноса или хранения.
          </p>
          <dl className="aw-facts">
            <div>
              <dt>Узел</dt>
              <dd>{health?.node_name || '—'}</dd>
            </div>
            <div>
              <dt>Последняя копия с AWG 2.0</dt>
              <dd>
                {failed
                  ? 'Нет данных'
                  : latest === undefined
                    ? 'Проверяем…'
                    : latest
                      ? formatDateTime(latest.created_at)
                      : 'Копия узла не найдена'}
              </dd>
            </div>
          </dl>
          <Link className="mt-3 text-primary" to="/settings/backup">
            Резервные копии панели ↗
          </Link>
        </section>
      </div>
      <SettingsAlert variant="warning" title="Храните архив в защищённом месте">
        В архиве могут быть ключи клиентов. При полной синхронизации HA данные AWG 2.0 копируются с основного узла, если
        там установлен этот компонент.
      </SettingsAlert>
    </div>
  )
}
