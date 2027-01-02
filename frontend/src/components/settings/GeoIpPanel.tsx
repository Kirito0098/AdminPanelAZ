import { useEffect, useState } from 'react'
import { CalendarClock, Copy, MapPin, RefreshCw } from 'lucide-react'
import {
  ApiError,
  getGeoIpStatus,
  getGeoIpUpdates,
  scheduleGeoIpUpdates,
  checkGeoIpUpdates,
  type GeoIpUpdateState,
} from '@/api/client'
import { Button } from '@/components/ui/button'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { formatDateTime } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import { DOCS } from '@/lib/docsUrls'
import type { GeoIpStatus } from '@/types'

export default function GeoIpPanel({
  locked,
  copyPath,
}: {
  locked: boolean
  copyPath: (path: string) => Promise<void>
}) {
  const [geoIpStatus, files] = useState<GeoIpStatus>()
  const [state, setState] = useState<GeoIpUpdateState>()
  const [geoIpLoading, wait] = useState(true)
  const [error, fail] = useState('')
  const [confirm, open] = useState(false)
  const geoLoaded = geoIpStatus?.loaded
  async function run(action: 'load' | 'check' | 'apply' | number) {
    wait(true)
    fail('')
    try {
      const result = await (typeof action === 'number'
        ? scheduleGeoIpUpdates(action)
        : action === 'load'
          ? getGeoIpUpdates()
          : checkGeoIpUpdates(action))
      setState(result)
      files(await getGeoIpStatus())
    } catch (e) {
      fail(e instanceof ApiError ? e.message : 'Не удалось получить состояние GeoIP')
    } finally {
      wait(false)
      open(false)
    }
  }
  useEffect(() => {
    void run('load')
  }, [])
  const disabled = locked || geoIpLoading
  return (
    <>
      <section>
        <div className="st-line">
          <h2>
            <MapPin />
            Локальные базы GeoIP
          </h2>
          <span>
            {geoIpLoading
              ? 'Проверяем…'
              : geoIpStatus
                ? geoLoaded
                  ? 'Локальная база'
                  : 'Онлайн-сервис'
                : 'Нет данных'}
          </span>
        </div>
        {(['city', 'asn'] as const).map((key) => {
          const size = geoIpStatus?.[`${key}_bytes`]
          const modified = geoIpStatus?.[`${key}_mtime`]
          const version = geoIpStatus?.[`${key}_version`]
          return (
            <div className="st-line st-divider" key={key}>
              <div>
                <b>GeoLite2 {key === 'city' ? 'City' : 'ASN'}</b>
                <small>{key === 'city' ? 'География подключений' : 'Сети и провайдеры'}</small>
              </div>
              <div>
                <b>
                  {size != null
                    ? formatBytes(size)
                    : !geoIpStatus
                      ? '—'
                      : geoIpStatus[`${key}_mmdb_exists`]
                        ? 'На диске'
                        : 'Нет файла'}
                </b>
                {version != null && <small>Сборка {new Date(version * 1000).toISOString().slice(0, 10)}</small>}
                {modified != null && <small>Изменён {new Date(modified * 1000).toLocaleDateString('ru-RU')}</small>}
              </div>
            </div>
          )
        })}

        <div className="st-line st-divider">
          <small>
            {state?.last_check
              ? 'Проверено · ' + formatDateTime(new Date(state.last_check * 1000))
              : 'Файлы на сервере панели'}
          </small>
          <Button
            variant="outline"
            disabled={geoIpLoading}
            onClick={() => void run(locked || error ? 'load' : 'check')}
          >
            <RefreshCw size={16} className={geoIpLoading ? 'animate-spin' : ''} />
            {locked || error ? 'Обновить состояние' : 'Проверить обновления'}
          </Button>
        </div>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : (
          state?.result && (
            <p role="status" className={state.failed ? 'st-alert' : 'text-sm'}>
              {state.result}
            </p>
          )
        )}
        {state?.available && !error && (
          <Button disabled={disabled} onClick={() => open(true)}>
            Обновить базы
          </Button>
        )}
      </section>
      <aside>
        <section>
          <h2>
            <CalendarClock />
            Автообновление
          </h2>
          <label className="grid gap-1 text-sm">
            Частота обновления
            <select
              aria-label="Частота обновления GeoIP"
              disabled={!state || disabled}
              value={state?.period ?? 0}
              onChange={(e) => void run(Number(e.target.value))}
            >
              <option value="0">Только вручную</option>
              <option value="1">Ежедневно</option>
              <option value="7">Каждую неделю</option>
              <option value="30">Каждые 30 дней</option>
            </select>
          </label>
          {state?.next_check && (
            <div className="st-line">
              <small>Следующая проверка</small>
              <b>{formatDateTime(new Date(state.next_check * 1000))}</b>
            </div>
          )}
          <small>
            Панель проверяет обе базы и устанавливает новые версии из входящей папки. Для загрузки файлов от MaxMind
            настройте отдельный источник.
          </small>
          {state?.incoming && (
            <div className="st-line st-divider">
              <div className="min-w-0 flex-1">
                <small>Входящая папка</small>
                <code className="block break-all text-xs">{state.incoming}</code>
              </div>
              <Button
                size="icon"
                variant="outline"
                aria-label="Копировать путь"
                onClick={() => void copyPath(state.incoming)}
              >
                <Copy size={16} />
              </Button>
            </div>
          )}
          <a href={DOCS.geoIp} target="_blank" rel="noreferrer" className="text-sm text-primary hover:underline">
            Инструкция по GeoIP
          </a>
        </section>
      </aside>
      <ConfirmDialog
        open={confirm}
        onOpenChange={open}
        title="Обновить локальные базы GeoIP?"
        description="Панель повторно проверит City и ASN. Новые версии заменят действующие файлы без перезапуска панели."
        confirmLabel="Обновить"
        loading={geoIpLoading}
        onConfirm={() => run('apply')}
      />
    </>
  )
}
