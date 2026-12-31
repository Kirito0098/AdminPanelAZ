import { useCallback, useEffect, useState } from 'react'
import {
  FileKey,
  LayoutDashboard,
  Ellipsis,
  Smartphone,
  Shield,
  MessagesSquare,
  Settings,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { NavLink, useLocation } from 'react-router-dom'
import { cn } from '@/lib/utils'
import { getRequestsCount } from '@/api/users'
import { getTgMeMessagesUnread, getTgMessagesUnreadTotal } from '@/tg-mini/api'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'

interface MiniTabItem {
  to: string
  label: string
  shortLabel?: string
  icon: LucideIcon
  end?: boolean
  featureKey?: string
  badge?: number
  badgeLabel?: string
}

function userTabs(unreadMessages: number): MiniTabItem[] {
  return [
    { to: '/', label: 'Мой VPN', icon: Shield, end: true },
    { to: '/devices', label: 'Устройства', icon: Smartphone },
    { to: '/messages', label: 'Поддержка', icon: MessagesSquare, badge: unreadMessages,
      badgeLabel: 'непрочитанных', featureKey: 'user_messaging' },
    { to: '/settings', label: 'Профиль', icon: Settings },
  ]
}

function adminTabs(pendingRequests: number, unreadMessages: number): MiniTabItem[] {
  return [
    { to: '/', label: 'Обзор', icon: LayoutDashboard, end: true, badge: pendingRequests, badgeLabel: 'заявок' },
    { to: '/clients', label: 'Абоненты', icon: Users, featureKey: 'user_management' },
    { to: '/configs', label: 'Конфиги', icon: FileKey },
    { to: '/messages', label: 'Обращения', icon: MessagesSquare, badge: unreadMessages,
      badgeLabel: 'непрочитанных', featureKey: 'user_messaging' },
    { to: '/more', label: 'Ещё', icon: Ellipsis },
  ]
}

function hapticSelect() {
  window.Telegram?.WebApp.HapticFeedback?.selectionChanged?.()
}

interface MiniBottomNavProps {
  isAdmin: boolean
  features?: Record<string, boolean>
}

function miniTabsForRole(
  isAdmin: boolean,
  pendingRequests: number,
  unreadMessages: number,
  features?: Record<string, boolean>,
): MiniTabItem[] {
  const tabs = isAdmin
    ? adminTabs(pendingRequests, unreadMessages)
    : userTabs(unreadMessages)
  return tabs.filter((tab) => {
    if (!tab.featureKey) return true
    return Boolean(features?.[tab.featureKey])
  })
}

export default function MiniBottomNav({ isAdmin, features }: MiniBottomNavProps) {
  const [pendingRequests, setPendingRequests] = useState(0)
  const [unreadMessages, setUnreadMessages] = useState(0)
  const { pathname } = useLocation()
  const requestsEnabled = isAdmin && Boolean(features?.user_provisioning)
  const chatEnabled = Boolean(features?.user_messaging)

  // restartKey: после одобрения заявки счётчик не должен ждать следующего
  // опроса — смена экрана обновляет бейдж сразу (Fider #46).
  const loadPending = () => {
    if (!requestsEnabled) return
    void getRequestsCount('pending')
      .then((count) => setPendingRequests(count))
      .catch(() => {})
  }
  useIntervalWhenVisible(loadPending, 60_000, {
    enabled: requestsEnabled,
    runOnMount: true,
    onBecomeVisible: loadPending,
    restartKey: pathname,
  })

  useEffect(() => {
    if (!chatEnabled) setUnreadMessages(0)
  }, [chatEnabled])

  const loadUnread = useCallback(() => {
    const request = isAdmin ? getTgMessagesUnreadTotal() : getTgMeMessagesUnread()
    void request
      .then((data) => setUnreadMessages(data.count))
      .catch(() => {})
  }, [isAdmin])
  useEffect(() => {
    if (!chatEnabled) return
    window.addEventListener('mini:messages-read', loadUnread)
    return () => window.removeEventListener('mini:messages-read', loadUnread)
  }, [chatEnabled, loadUnread])
  useIntervalWhenVisible(loadUnread, 30_000, {
    enabled: chatEnabled,
    runOnMount: true,
    onBecomeVisible: loadUnread,
    restartKey: pathname,
  })

  const tabs = miniTabsForRole(isAdmin, requestsEnabled ? pendingRequests : 0, unreadMessages, features)
  const compact = tabs.length > 3

  return (
    <nav className={cn('tg-mini-tabs', compact && 'is-compact')} aria-label="Навигация мини-приложения">
      {tabs.map((tab) => {
        const Icon = tab.icon
        const caption = compact && tab.shortLabel ? tab.shortLabel : tab.label
        return (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.end}
            title={tab.label}
            aria-label={tab.badge ? [tab.label, tab.badge, tab.badgeLabel ?? 'ожидает'].join(' ') : tab.label}
            onClick={hapticSelect}
            className={({ isActive }) => cn('tg-mini-tab', (isActive || (tab.to === '/more' && ['/settings', '/unlock-codes'].includes(pathname)) || (tab.to === '/' && pathname === '/requests')) && 'is-active')}
          >
            <span className="tg-mini-tab-icon-wrap">
              <Icon size={compact ? 20 : 22} className="tg-mini-tab-icon" aria-hidden />
              {tab.badge != null && tab.badge > 0 && (
                <span className="tg-mini-tab-badge" aria-label={`${tab.badge} ${tab.badgeLabel ?? 'ожидает'}`}>
                  {tab.badge > 9 ? '9+' : tab.badge}
                </span>
              )}
            </span>
            <span className="tg-mini-tab-label">{caption}</span>
          </NavLink>
        )
      })}
    </nav>
  )
}
