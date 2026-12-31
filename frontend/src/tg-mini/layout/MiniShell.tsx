import { useEffect, useState } from 'react'
import PanelBrand from '@/components/PanelBrand'
import { Settings } from 'lucide-react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { getTgMiniPublicConfig } from '@/tg-mini/api'
import { openExternalLink } from '@/tg-mini/lib/shareDownloadLink'
import { Button } from '@/components/ui/button'
import { useTelegramDialogBack } from '@/tg-mini/lib/telegramBack'
import Spinner from '@/components/ui/Spinner'
import MiniBottomNav from '@/tg-mini/components/MiniBottomNav'

export default function MiniShell() {
  useTelegramDialogBack()
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])
  const { status, error, notLinked, settings, features, isAdmin, retryAuth } = useTgAuth()
  const [botUsername, setBotUsername] = useState<string | null>(null)

  useEffect(() => {
    if (status !== 'error' && status !== 'no-telegram') return
    let alive = true
    void getTgMiniPublicConfig()
      .then((data) => {
        if (alive) setBotUsername(data.bot_username)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [status])

  if (status === 'loading') {
    return (
      <div className="tg-mini-center">
        <Spinner />
        <p className="tg-mini-muted">Авторизация...</p>
      </div>
    )
  }

  if (status === 'no-telegram' || status === 'error') {
    const botUrl = botUsername ? `https://t.me/${botUsername}` : null
    return (
      <div className="tg-mini-center tg-mini-error-panel">
        <PanelBrand label="AdminPanelAZ" />
        {status === 'no-telegram' ? (
          <p className="tg-mini-muted">
            Откройте Mini App кнопкой в боте
            {botUsername ? ` @${botUsername}` : ''}: браузер не передаёт данные Telegram.
          </p>
        ) : (
          <>
            {!notLinked && (
              <p className="tg-mini-muted">Не удалось войти. Подождите минуту и нажмите «Повторить».</p>
            )}
            {notLinked && <p className="tg-mini-muted">
              Возможно, аккаунт Telegram не привязан к панели. Откройте бота и отправьте{' '}
              <code className="font-mono">/link &lt;код&gt;</code> — код выдаёт администратор в панели,
              раздел «Мой профиль».
            </p>}
            {error && <p className="tg-mini-muted text-xs">{error}</p>}
          </>
        )}
        <div className="flex flex-wrap items-center justify-center gap-2">
          {botUrl && (
            <Button type="button" onClick={() => openExternalLink(botUrl)}>
              Открыть бота
            </Button>
          )}
          {status === 'error' && (
            <Button type="button" variant={botUrl ? 'outline' : 'default'} onClick={() => void retryAuth()}>
              Повторить
            </Button>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="tg-mini-shell">
      <header className="tg-mini-header">
        <PanelBrand label="AdminPanelAZ" />
        <span className="tg-mini-account" title={settings?.username}>
          {settings?.username || (isAdmin ? 'Администратор' : 'Абонент')}
        </span>
        {isAdmin && (
          <NavLink to="/settings" className="tg-mini-preferences" aria-label="Настройки">
            <Settings size={19} aria-hidden />
          </NavLink>
        )}
      </header>

      <main className="tg-mini-main">
        <Outlet />
      </main>

      <MiniBottomNav isAdmin={isAdmin} features={features} />
    </div>
  )
}
