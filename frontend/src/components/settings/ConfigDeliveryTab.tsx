import { useCallback, useEffect, useState } from 'react'
import { Route, ArrowRight, ShieldCheck, Users } from 'lucide-react'
import { Link } from 'react-router-dom'
import { ApiError, getSecuritySettings, updateSecuritySettings } from '@/api/client'
import RouteResultsPanel from '@/components/settings/RouteResultsPanel'
import PortalAppLinksCard from '@/components/settings/PortalAppLinksCard'
import SettingsAlert from '@/components/settings/SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import type { SecuritySettings } from '@/types'

export default function ConfigDeliveryTab({ part }: { part: 'apps' | 'public' | 'routes' }) {
  const { success, error: notifyError } = useNotifications()
  const { isEnabled } = useFeatureModules()
  const openvpnEnabled = isEnabled('openvpn')
  const securityEnabled = isEnabled('security')
  const routingEnabled = isEnabled('routing')
  const [settings, setSettings] = useState<SecuritySettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    setLoadError(null)
    return getSecuritySettings()
      .then(setSettings)
      .catch((err) => {
        setLoadError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
        notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
      })
      .finally(() => setLoading(false))
  }, [notifyError])

  useEffect(() => {
    if (part !== 'apps' && openvpnEnabled && securityEnabled) void load()
  }, [load, part, openvpnEnabled, securityEnabled])

  const savePublicDownload = async (enabled: boolean) => {
    setSaving(true)
    try {
      const updated = await updateSecuritySettings({
        public_download_enabled: enabled,
      })
      setSettings(updated)
      success('Настройки выдачи профилей сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  if (part === 'apps' || !openvpnEnabled)
    return (
      <div className="st vd">
        <PortalAppLinksCard />
      </div>
    )
  if (securityEnabled && loading) return <Spinner label="Загрузка настроек выдачи профилей…" />
  if (securityEnabled && (loadError || !settings))
    return (
      <SettingsAlert variant="danger" title="Не удалось загрузить настройки выдачи">
        {loadError}
        <Button variant="outline" onClick={() => void load()}>
          Повторить
        </Button>
      </SettingsAlert>
    )
  const access = securityEnabled && !!settings?.public_download_enabled
  return (
    <div className="st vd">
      {!securityEnabled ? (
        <SettingsAlert variant="info">Публичные ссылки недоступны: модуль «Безопасность» отключён.</SettingsAlert>
      ) : (
        <section className="vd-access">
          <div>
            <h2>
              <ShieldCheck />
              {access ? 'Доступ по ссылке открыт' : 'Требуется вход в панель'}
            </h2>
            <small>
              {access ? 'Любой со ссылкой может' : 'После включения любой со ссылкой сможет'} без входа
              скачать файлы основного узла для пользователей, даже если у вас открыт другой узел.
            </small>
          </div>
          {part === 'public' ? (
            <Button disabled={saving} onClick={() => void savePublicDownload(!access)}>
              {saving ? 'Сохранение…' : access ? 'Закрыть доступ по ссылке' : 'Открыть доступ по ссылке'}
            </Button>
          ) : (
            <Button variant="outline" asChild>
              <Link to="/settings/config_delivery?part=public">
                Настроить доступ <ArrowRight />
              </Link>
            </Button>
          )}
        </section>
      )}
      {routingEnabled ? (
        <div className="vd-files">
          <RouteResultsPanel showPublicLinks={access} />
        </div>
      ) : (
        <SettingsAlert variant="info">Для просмотра файлов включите модуль «Маршрутизация».</SettingsAlert>
      )}
      <div className="st-line">
        {routingEnabled && (
          <Link to="/routing">
            <Route />
            Маршрутизация
          </Link>
        )}
        {isEnabled('client_portal') && (
          <Link to="/users?tab=portal">
            <Users />
            Портал и коды
          </Link>
        )}
      </div>
    </div>
  )
}
