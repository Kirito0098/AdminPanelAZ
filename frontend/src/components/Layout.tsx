import PanelBrand from './PanelBrand'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { LogOut, Menu, Moon, Star, Sun, User } from 'lucide-react'
import NodeSelector from '@/components/NodeSelector'
import NotificationBell from '@/components/notifications/NotificationBell'
import ActiveNodeChangedBanner from '@/components/ActiveNodeChangedBanner'
import PublicationBanner from '@/components/PublicationBanner'
import HaScopeEnforcer from '@/components/HaScopeEnforcer'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { cn } from '@/lib/utils'
import { DOCS, FEEDBACK_URL, REPO_URL } from '@/lib/docsUrls'
import { ApiError } from '@/api/client'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { getMessageUnreadCount } from '@/api/messages'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { usePendingRequestsCount } from '@/context/NotificationCenterContext'
import { useNotifications } from '@/context/NotificationContext'
import { useTheme } from '@/context/ThemeContext'
import {
  getVisibleSidebarNav,
  isSidebarItemActive,
  showNodeSelector,
  SIDEBAR_NAV,
  type SidebarNavItem,
} from '@/components/nav/sidebarNav'
import { SidebarNavGroup } from '@/components/nav/SidebarNavGroup'
import { readGroupOpen, writeGroupOpen } from '@/components/nav/sidebarPrefs'
import LiveClock from './noc/LiveClock'
import { ROLE_LABELS } from '@/components/settings/settingsLabels'

function SidebarNavLink({
  item,
  onNavigate,
  requestsBadge,
}: {
  item: SidebarNavItem
  onNavigate?: () => void
  requestsBadge?: number
}) {
  const Icon = item.icon
  const sidebarCounter = 'absolute right-2 top-1/2 z-10 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-full bg-primary text-[10px] font-semibold text-primary-foreground'
  const showRequests = item.to === '/users' && requestsBadge != null && requestsBadge > 0

  return (
    <div className="relative">
      <NavLink
        to={item.to}
        end={item.end}
        onClick={onNavigate}
        className={({ isActive }) =>
          cn(
            'orientation-compact-sidebar-link group relative flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] font-medium transition-colors max-lg:min-h-[44px]',
            (showRequests || (item.badge ?? 0) > 0) && 'pr-12',
            isActive
              ? 'bg-primary/10 text-primary'
              : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground',
          )
        }
      >
        {({ isActive }) => (
          <>
            <Icon
              size={18}
              strokeWidth={1.75}
              className={cn('shrink-0', isActive ? 'text-primary' : 'group-hover:text-foreground')}
              aria-hidden
            />
            <span className="min-w-0 flex-1 truncate leading-snug">{item.label}</span>
            {item.badge != null && item.badge > 0 ? (
              <span className={sidebarCounter} title={`Непрочитанных сообщений — ${item.badge}`}>
                {item.badge > 9 ? '9+' : item.badge}
              </span>
            ) : null}
          </>
        )}
      </NavLink>
      {showRequests ? (
        <Link
          to="/users?requests=1"
          onClick={onNavigate}
          title="Заявки ждут решения"
          aria-label={`Заявки ждут решения — ${requestsBadge}`}
          className={cn(sidebarCounter, "after:absolute after:-inset-2 max-lg:after:-inset-3 transition-colors hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background")}
        >
          {requestsBadge > 9 ? '9+' : requestsBadge}
        </Link>
      ) : null}
    </div>
  )
}

function useSidebar() {
  const { user, logout } = useAuth()
  const { error: notifyError } = useNotifications()
  const { isEnabled, loading: featuresLoading, features } = useFeatureModules()
  const handleLogout = async () => {
    try {
      await logout()
    } catch (err) {
      const detail = err instanceof ApiError ? err.message : ''
      notifyError(
        detail
          ? `Не удалось выйти. Сессия остаётся активной. ${detail}`
          : 'Не удалось выйти. Сессия остаётся активной — проверьте подключение и попробуйте ещё раз.',
      )
    }
  }
  const { theme, toggleTheme } = useTheme()
  // Живой счётчик из общего SSE-потока: не застывает до перезагрузки страницы.
  const pendingRequestsCount = usePendingRequestsCount()
  const location = useLocation()
  // Свёрнутость групп: одна точка хранения на весь сайдбар.
  const [groupOpen, setGroupOpen] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(SIDEBAR_NAV.groups.map((group) => [group.id, readGroupOpen(group.id)])),
  )
  const initials = user?.username?.slice(0, 2).toUpperCase() ?? '?'
  const profileItem: SidebarNavItem = {
    to: '/settings/personal',
    label: 'Мой профиль',
    icon: User,
    end: false,
    adminOnly: false,
    featureKey: null,
  }
  // Без кэша до загрузки модулей фильтруем пункты как выключенные: иначе на секунду
  // мигают отключённые разделы и вытесняют остальные за границу сайдбара.
  const hasCachedFeatures = Object.keys(features).length > 0
  const navFeatureEnabled = (key: string) =>
    featuresLoading && !hasCachedFeatures ? false : isEnabled(key)
  const visibleNav = getVisibleSidebarNav(user?.role, navFeatureEnabled)

  // Один опрос для обеих версий меню, в том числе при открытой мобильной панели.
  const mailbox = visibleNav.pinned.some((item) => item.to === '/messages') ? user?.id : null
  const [unread, setUnread] = useState<{ owner: number; count: number }>()
  const latest = useLatestRequest(mailbox)
  const refreshUnread = useCallback(async () => {
    if (mailbox == null) return
    const current = latest.begin()
    try {
      const { count } = await getMessageUnreadCount()
      if (current()) setUnread({ owner: mailbox, count })
    } catch {
      // При временной ошибке сохраняем последнее известное значение.
    }
  }, [latest, mailbox])
  useEffect(() => {
    if (mailbox == null) return
    window.addEventListener('messages-read', refreshUnread)
    return () => window.removeEventListener('messages-read', refreshUnread)
  }, [mailbox, refreshUnread])
  useIntervalWhenVisible(refreshUnread, 60_000, {
    enabled: mailbox != null,
    runOnMount: true,
    onBecomeVisible: refreshUnread,
    restartKey: mailbox,
  })
  const messagesUnread = unread && unread.owner === mailbox ? unread.count : undefined
  const pinnedItems = visibleNav.pinned.map((item) =>
    item.to === '/messages' ? { ...item, badge: messagesUnread } : item,
  )
  const footerItem = visibleNav.footer ?? profileItem

  // Активная группа раскрыта; вручную её можно свернуть, но переход в группу
  // снова её раскрывает. Зависимость — только набор активных id, не весь рендер.
  const activeGroupKey = visibleNav.groups
    .filter((group) => group.items.some((item) => isSidebarItemActive(item, location.pathname)))
    .map((group) => group.id)
    .join('|')

  useEffect(() => {
    if (!activeGroupKey) return
    const ids = activeGroupKey.split('|')
    setGroupOpen((prev) => {
      if (ids.every((id) => prev[id] !== false)) return prev
      const next = { ...prev }
      for (const id of ids) next[id] = true
      return next
    })
  }, [activeGroupKey, location.pathname])

  const toggleGroupOpen = (id: string, open: boolean) => {
    setGroupOpen((prev) => ({ ...prev, [id]: open }))
    writeGroupOpen(id, open)
  }

  const sectionTitle = [...pinnedItems, ...visibleNav.groups.flatMap((group) => group.items), footerItem]
    .find((item) => isSidebarItemActive(item, location.pathname))?.label

  return {
    user, theme, toggleTheme, handleLogout, initials, visibleNav, pinnedItems, footerItem,
    pendingRequestsCount, groupOpen, toggleGroupOpen, sectionTitle,
  }
}

function SidebarContent({ sidebar, onNavigate }: {
  sidebar: ReturnType<typeof useSidebar>
  onNavigate?: () => void
}) {
  const {
    user, theme, toggleTheme, handleLogout, initials, visibleNav, pinnedItems, footerItem,
    pendingRequestsCount, groupOpen, toggleGroupOpen,
  } = sidebar
  const themeToggle = (
    <Button
      variant="ghost"
      size="icon"
      className="h-8 w-8 shrink-0 max-lg:h-11 max-lg:w-11"
      onClick={() => toggleTheme()}
      aria-label={theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
    >
      {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
    </Button>
  )

  const logoutButton = (
    <Button
      variant="ghost"
      size="icon"
      className="h-8 w-8 shrink-0 max-lg:h-11 max-lg:w-11 text-destructive hover:bg-destructive/10 hover:text-destructive"
      onClick={() => void handleLogout()}
      aria-label="Выйти"
      title="Выйти"
    >
      <LogOut size={16} />
    </Button>
  )

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="orientation-compact-sidebar-header shrink-0 flex h-16 items-center border-b border-border/60 px-5">
        <PanelBrand label="AntiZapret" />
      </div>

      <nav
        className="orientation-compact-sidebar-nav flex min-h-0 flex-1 flex-col overflow-y-auto px-3 py-3"
        aria-label="Основная навигация"
      >
        <ul className="space-y-0.5">
          {pinnedItems.map((item) => (
            <li key={item.to}>
              <SidebarNavLink
                item={item}
                onNavigate={onNavigate}
                requestsBadge={pendingRequestsCount}
              />
            </li>
          ))}
        </ul>

        {visibleNav.groups.map((group) => {
          const open = groupOpen[group.id] ?? group.defaultOpen ?? true
          return (
            <div key={group.id}>
              <SidebarNavGroup
                id={group.id}
                label={group.label}
                open={open}
                onToggle={() => toggleGroupOpen(group.id, !open)}
              >
                {group.items.map((item) => (
                  <li key={item.to}>
                    <SidebarNavLink item={item} onNavigate={onNavigate} />
                  </li>
                ))}
              </SidebarNavGroup>
            </div>
          )
        })}
      </nav>

      <nav className="shrink-0 border-t border-border/60 px-3 py-2" aria-label="Настройки">
        <SidebarNavLink item={footerItem} onNavigate={onNavigate} />
      </nav>

      <div className="orientation-compact-sidebar-footer shrink-0 border-t border-border/60 p-3 pb-safe">
        <div className="orientation-compact-sidebar-footer-stack space-y-2">
          <div className="flex items-center gap-2">
            <Avatar className="h-9 w-9 shrink-0">
              <AvatarFallback className="bg-primary/15 text-xs font-semibold text-foreground">{initials}</AvatarFallback>
            </Avatar>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium leading-tight" title={user?.username}>{user?.username}</p>
              <p className="text-xs text-muted-foreground">
                {user?.role ? ROLE_LABELS[user.role] : '—'}
              </p>
            </div>
            {themeToggle}
            {logoutButton}
          </div>
          <div className="flex flex-wrap justify-center gap-x-3 text-[11px] text-muted-foreground [&>a:hover]:text-foreground [&>a:hover]:underline [&>a]:py-1 [&>a]:underline-offset-2">
            <a href={DOCS.index} target="_blank" rel="noopener noreferrer">
              Руководства
            </a>
            {user?.role === 'admin' && (
              <Link to="/settings/support" onClick={onNavigate}>Поддержка проекта</Link>
            )}
            <a href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer">
              Обратная связь
            </a>
            <a
              href={REPO_URL}
              target="_blank"
              rel="noopener noreferrer"
              title="Понравился проект? Поставьте звезду на GitHub"
              className="flex items-center gap-1"
            >
              <Star size={12} aria-hidden />
              GitHub
            </a>
          </div>
        </div>

        <div className="orientation-compact-sidebar-footer-inline hidden items-center gap-2">
          <Avatar className="h-8 w-8 shrink-0">
            <AvatarFallback className="bg-primary/15 text-xs font-semibold text-foreground">{initials}</AvatarFallback>
          </Avatar>
          <p className="min-w-0 flex-1 truncate text-sm font-medium">{user?.username}</p>
          {themeToggle}
          {logoutButton}
        </div>
      </div>
    </div>
  )
}

export default function Layout() {
  const sidebar = useSidebar()
  const { isSettingsTabEnabled } = useFeatureModules()
  const [publicationPending, setPublicationPending] = useState(false)
  const { sectionTitle } = sidebar
  const { pathname, search } = useLocation()
  const menuRef = useRef<HTMLButtonElement>(null)
  const [mobileOpen, setMobileOpen] = useState(false)
  const mainRef = useRef<HTMLElement>(null)

  return (
    <div className="flex min-h-dscreen bg-background">
      {/* Кнопка, а не ссылка с якорем: панель может жить под подпутём с <base>. */}
      <button
        type="button"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-md focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:text-primary-foreground"
        onClick={() => mainRef.current?.focus()}
      >
        К содержимому
      </button>
      <HaScopeEnforcer />
      <aside className="hidden h-dscreen w-60 shrink-0 overflow-hidden border-r border-border/80 bg-card dark:bg-[#141416] lg:sticky lg:top-0 lg:block">
        <SidebarContent sidebar={sidebar} />
      </aside>

      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent
          side="left"
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            menuRef.current?.focus()
          }}
          className="orientation-compact-sidebar-sheet flex h-dscreen max-h-dscreen w-72 flex-col overflow-hidden p-0"
        >
          <SheetHeader className="sr-only">
            <SheetTitle>Навигация</SheetTitle>
            <SheetDescription>Меню разделов панели</SheetDescription>
          </SheetHeader>
          <SidebarContent sidebar={sidebar} onNavigate={() => setMobileOpen(false)} />
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="orientation-compact-header sticky top-0 z-40 flex min-h-14 items-center gap-1.5 border-b bg-background/95 px-3 pt-safe backdrop-blur lg:min-h-16 sm:gap-4 sm:px-4 lg:px-6 lg:pt-0">
          <Button
            variant="ghost"
            size="icon"
            ref={menuRef}
            className="h-11 w-11 shrink-0 lg:hidden"
            aria-expanded={mobileOpen}
            aria-haspopup="dialog"
            aria-label="Открыть меню"
            onClick={() => setMobileOpen(true)}
          >
            <Menu size={20} />
          </Button>
          <div className="flex min-w-0 flex-1 items-baseline gap-2">
            {/* Бренд — не заголовок: единственный H1 страницы приходит из PageSectionHeader. */}
            <span className="block truncate text-[13px] font-semibold leading-tight tracking-tight sm:text-sm">
              AntiZapret<span className="hidden min-[380px]:inline"> VPN</span>
            </span>
            {sectionTitle ? (
              <span className="hidden truncate text-xs text-muted-foreground md:inline">/ {sectionTitle}</span>
            ) : null}
          </div>
          <div className="flex shrink-0 items-center gap-2 sm:gap-3">
            {showNodeSelector(pathname, sidebar.user?.role, search) && (
              <>
                <div className="sm:hidden">
                  <NodeSelector compact />
                </div>
                <div className="hidden sm:block">
                  <NodeSelector />
                </div>
              </>
            )}
            {/* Один экземпляр: два колокола давали дубли тостов и SSE. */}
            <NotificationBell />
            <span className="orientation-compact-header-subtitle hidden sm:inline">
              <LiveClock />
            </span>
          </div>
        </header>

        <main ref={mainRef} tabIndex={-1} className="mx-auto w-full max-w-[1750px] flex-1 p-4 outline-none lg:px-8 lg:py-6">
          <ActiveNodeChangedBanner />
          {sidebar.user?.role === 'admin' && isSettingsTabEnabled('vpn_network') && (
            <PublicationBanner onPendingChange={setPublicationPending} />
          )}
          <Outlet context={{ publicationPending }} />
        </main>
      </div>
    </div>
  )
}
