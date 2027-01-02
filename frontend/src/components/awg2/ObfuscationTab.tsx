import { FileKey, RefreshCw, SlidersHorizontal, LockKeyhole } from 'lucide-react'
import { useEffect, useState } from 'react'
import { getAwg2Obfuscation } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import Spinner from '@/components/ui/Spinner'
import { useNode } from '@/context/NodeContext'
import { formatDateTime } from '@/lib/datetime'
import type { Awg2HealthResponse, Awg2ObfuscationResponse } from '@/types'

export default function ObfuscationTab({ health }: { health: Awg2HealthResponse | null }) {
  const { activeNode } = useNode()
  const [version, refresh] = useState(0)
  const [error, setError] = useState('')
  const [profile, setProfile] = useState<Awg2ObfuscationResponse>()
  const [busy, setBusy] = useState(true)
  useEffect(() => {
    let live = true
    if (!health?.installed) return
    setBusy(true)
    setError('')
    getAwg2Obfuscation()
      .then((data) => {
        if (live) setProfile(data)
      })
      .catch((err) => {
        if (live) setError(err instanceof Error ? err.message : 'Ошибка чтения с узла')
      })
      .finally(() => {
        if (live) setBusy(false)
      })
    return () => {
      live = false
    }
  }, [activeNode?.id, health?.installed, version])
  const reload = () => refresh((n) => n + 1)
  if (!health?.installed) return null
  if (busy) return <Spinner label="Загрузка обфускации…" />
  if (error)
    return (
      <div className="space-y-4">
        <SettingsAlert variant="danger" title="Не удалось загрузить профиль обфускации">
          {error}
        </SettingsAlert>
        <Button variant="outline" size="sm" onClick={reload}>
          Повторить
        </Button>
      </div>
    )
  const preview = Object.entries(profile?.params ?? {}).filter(([key]) => !/^I\d+$/i.test(key))
  const created = profile?.generated ? formatDateTime(profile.generated) : null
  return (
    <div className="aw-panels">
      <div className="aw-nets">
        <section className="aw-box">
          <header>
            <h2>
              <FileKey />
              Действующий профиль
            </h2>
            <Button variant="outline" size="sm" disabled={busy} onClick={reload}>
              <RefreshCw />
              Перечитать
            </Button>
          </header>
          {profile?.preset || preview.length ? (
            <Facts
              rows={[
                ['Пресет', profile?.preset],
                ['Шаблон', profile?.template],
                ['Отпечаток', profile?.fp],
                ['Хост', profile?.host],
                ['MTU', profile?.mtu],
                ['Создан', created],
              ]}
            />
          ) : (
            <p>Профиль на узле ещё не создан.</p>
          )}
        </section>
        <section className="aw-box">
          <header>
            <h2>
              <SlidersHorizontal />
              Параметры на узле
            </h2>
            <small>Без I-пакетов</small>
          </header>
          {preview.length ? <Facts rows={preview} /> : <p>Узел не передал параметры.</p>}
          <div className="aw-note">
            <strong>
              <LockKeyhole />
              Только просмотр
            </strong>
            <p>
              Панель временно блокирует смену профиля. Если настройки клиента и сервера разойдутся, подключение
              прервётся.
            </p>
          </div>
        </section>
      </div>
    </div>
  )
}

function Facts({ rows }: { rows: [string, string | number | null | undefined][] }) {
  return (
    <dl className="aw-facts">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  )
}
