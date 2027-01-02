// frontend/src/components/nav/sidebarNav.ts
import type { LucideIcon } from 'lucide-react'
import {
  Activity,
  Cable,
  FileText,
  GitBranch,
  Globe,
  LayoutDashboard,
  MessageSquare,
  Network,
  Send,
  Settings,
  Settings2,
  Shield,
  Users,
} from 'lucide-react'

export type SidebarNavItem = {
  to: string
  label: string
  icon: LucideIcon
  end: boolean
  adminOnly: boolean
  featureKey: string | null
  featureAnyOf?: readonly string[]
  badge?: number
}

type SidebarNavGroup = {
  /** Стабильный ключ: по нему запоминается свёрнутость группы. */
  id: string
  label: string
  items: SidebarNavItem[]
  /** По умолчанию группы раскрыты — первый заход не должен прятать обзор. */
  defaultOpen?: boolean
}

type SidebarNav = {
  pinned: SidebarNavItem[]
  groups: SidebarNavGroup[]
  /** «Настройки» для админа; не-админу Layout подставляет «Мой профиль». */
  footer: SidebarNavItem | null
}

const PINNED: SidebarNavItem[] = [
  { to: '/', label: 'Клиенты', icon: LayoutDashboard, end: true, adminOnly: false, featureKey: 'clients_page' },
  {
    to: '/users',
    label: 'Абоненты',
    icon: Users,
    end: false,
    adminOnly: true,
    featureKey: 'user_provisioning',
  },
  {
    to: '/messages',
    label: 'Обращения',
    icon: MessageSquare,
    end: false,
    adminOnly: true,
    featureKey: 'user_messaging',
  },
  {
    // Та же страница «Наблюдение», что и вкладки: гард по флагам, а не adminOnly,
    // чтобы роль user с включённым traffic_sync сохранила доступ к трафику.
    to: '/monitoring',
    label: 'Наблюдение',
    icon: Activity,
    end: false,
    adminOnly: false,
    featureKey: null,
    featureAnyOf: ['logs_dashboard', 'traffic_sync', 'server_monitor', 'action_logs'] as const,
  },
]

const GROUPS: SidebarNavGroup[] = [
  {
    id: 'network',
    label: 'Сеть',
    defaultOpen: true,
    items: [
      {
        to: '/nodes',
        label: 'Инфраструктура',
        icon: Network,
        end: false,
        adminOnly: true,
        featureKey: null,
        featureAnyOf: ['nodes', 'proxy_nodes'],
      },
      { to: '/routing', label: 'Маршрутизация', icon: GitBranch, end: false, adminOnly: true, featureKey: 'routing' },
      { to: '/dns', label: 'DNS', icon: Globe, end: true, adminOnly: true, featureKey: 'openvpn' },
    ],
  },
  {
    id: 'protocols',
    label: 'Протоколы',
    defaultOpen: true,
    items: [
      { to: '/protocols/antizapret', label: 'AntiZapret', icon: Settings2, end: false, adminOnly: true, featureKey: 'antizapret_config' },
      { to: '/protocols/openvpn', label: 'OpenVPN', icon: Cable, end: false, adminOnly: true, featureKey: 'openvpn' },
      { to: '/protocols/warper', label: 'AZ-WARP', icon: Globe, end: false, adminOnly: true, featureKey: 'warper' },
      { to: '/protocols/awg2', label: 'AWG 2.0', icon: Shield, end: false, adminOnly: true, featureKey: 'awg2' },
    ],
  },
  {
    id: 'system',
    label: 'Система',
    defaultOpen: true,
    items: [
      { to: '/telegram', label: 'Telegram', icon: Send, end: false, adminOnly: true, featureKey: 'telegram' },
      { to: '/edit-files', label: 'Редактор файлов', icon: FileText, end: false, adminOnly: true, featureKey: 'edit_files' },
    ],
  },
]

const FOOTER: SidebarNavItem = {
  to: '/settings',
  label: 'Настройки',
  icon: Settings,
  end: false,
  adminOnly: true,
  featureKey: null,
}

/** Группы без учёта ролей и флагов — по ним Layout запоминает свёрнутость. */
export const SIDEBAR_NAV: Pick<SidebarNav, 'groups'> = {
  groups: GROUPS,
}

function isSidebarNavItemVisible(
  item: SidebarNavItem,
  userRole: string | undefined,
  isEnabled: (key: string) => boolean,
): boolean {
  // Остальные вкладки «Наблюдения» доступны только администратору.
  if (item.to === '/monitoring' && userRole !== 'admin') return isEnabled('traffic_sync')
  if (item.featureAnyOf?.length) {
    if (!item.featureAnyOf.some((key) => isEnabled(key))) return false
  } else if (item.featureKey && !isEnabled(item.featureKey)) {
    return false
  }
  if (item.adminOnly) return userRole === 'admin'
  return true
}

export function getVisibleSidebarNav(
  userRole: string | undefined,
  isEnabled: (key: string) => boolean,
): SidebarNav {
  return {
    pinned: PINNED.filter((item) => isSidebarNavItemVisible(item, userRole, isEnabled))
      .map((item) => item.to === '/' && userRole !== 'admin' ? { ...item, label: 'Мои конфиги' } : item),
    groups: GROUPS.map((group) => ({
      ...group,
      items: group.items.filter((item) => isSidebarNavItemVisible(item, userRole, isEnabled)),
    })).filter((group) => group.items.length > 0),
    footer: isSidebarNavItemVisible(FOOTER, userRole, isEnabled) ? FOOTER : null,
  }
}

/** На общих страницах смена активного узла не влияет на показанные данные. */
export function showNodeSelector(pathname: string, role: string | undefined, search = ''): boolean {
  const path = pathname.toLowerCase().replace(/\/+$/, '') || '/'
  if (path === '/') return role === 'admin'
  if (/^\/(users|messages|subscription|telegram|nodes)(\/|$)/.test(path)) return false
  if (path === '/settings' || path.startsWith('/settings/')) {
    if (role !== 'admin') return false
    const params = new URLSearchParams(search)
    const part = params.get('part')
    return (path === '/settings' && params.get('scope') === 'node') ||
      (path === '/settings/maintenance' && part !== 'storage') ||
      (path === '/settings/backup' && part === 'nodeBackup') ||
      (path === '/settings/config_delivery' && part === 'routes')
  }
  return true
}

/** Активность пункта — как у NavLink с его `end`. */
export function isSidebarItemActive(item: SidebarNavItem, pathname: string): boolean {
  if (item.end) return pathname === item.to
  const base = item.to.endsWith('/') ? item.to : `${item.to}/`
  return pathname === item.to || pathname.startsWith(base)
}
