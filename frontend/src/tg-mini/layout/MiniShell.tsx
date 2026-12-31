import { Suspense, useEffect } from 'react'
import PanelBrand from '@/components/PanelBrand'
import { Outlet, useLocation } from 'react-router-dom'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { useTelegramDialogBack } from '@/tg-mini/lib/telegramBack'
import Spinner from '@/components/ui/Spinner'
import { lazyWithRetry } from '@/lib/lazyWithRetry'
import GuestEntry from '@/tg-mini/components/GuestEntry'

const MiniBottomNav = lazyWithRetry(() => import('@/tg-mini/components/MiniBottomNav'))

export default function MiniShell() {
  useTelegramDialogBack()
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])
  const { status, issue, settings, features, isAdmin, retryAuth } = useTgAuth()

  if (status === 'loading') {
    return (
      <div className="tg-mini-center">
        <Spinner />
        <p className="tg-mini-muted">Авторизация...</p>
      </div>
    )
  }

  if (status === 'no-telegram' || status === 'error') {
    return <GuestEntry issue={status === 'no-telegram' ? 'outside' : issue ?? 'temporary'} retry={retryAuth} />
  }

  return (
    <div className="tg-mini-shell">
      <header className="tg-mini-header">
        <PanelBrand label="AdminPanelAZ" />
        <span className="tg-mini-account" title={settings?.username}>
          {settings?.username || (isAdmin ? 'Администратор' : 'Абонент')}
        </span>
      </header>

      <main className="tg-mini-main">
        <Outlet />
      </main>

      <Suspense fallback={null}>
        <MiniBottomNav isAdmin={isAdmin} features={features} />
      </Suspense>
    </div>
  )
}
