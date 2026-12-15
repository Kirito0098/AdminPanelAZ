import type { LucideIcon } from 'lucide-react'
import {
  Activity,
  Archive,
  Bell,
  Download,
  FlaskConical,
  Globe,
  Heart,
  Puzzle,
  RefreshCw,
  Router,
  Server,
  Shield,
  User,
  Users,
  Wrench,
} from 'lucide-react'
import { SECTION_META } from '@/components/settings/settingsLabels'

export type SettingsSection =
  | 'personal'
  | 'users'
  | 'security'
  | 'config_delivery'
  | 'maintenance'
  | 'backup'
  | 'monitoring'
  | 'panel_notify'
  | 'vpn_network'
  | 'modules'
  | 'updates'
  | 'panel_ops'
  | 'tests'
  | 'support'

type SettingsTabKey =
  | 'backup'
  | 'maintenance'
  | 'panel_ops'
  | 'security'
  | 'tests'
  | 'users'
  | 'updates'
  | 'vpn_network'
  | 'monitoring'

interface SettingsNavItem {
  id: SettingsSection
  label: string
  icon: LucideIcon
  description: string
  settingsTab?: SettingsTabKey
  adminOnly?: boolean
}

export interface SettingsNavGroup {
  label: string
  description?: string
  adminOnly?: boolean
  icon: LucideIcon
  items: SettingsNavItem[]
}

function navItem(
  id: SettingsSection,
  icon: LucideIcon,
  extra?: Pick<SettingsNavItem, 'settingsTab' | 'adminOnly'>,
): SettingsNavItem {
  const meta = SECTION_META[id]
  return {
    id,
    label: meta.title,
    icon,
    description: meta.description,
    ...extra,
  }
}

const SETTINGS_NAV_GROUPS: SettingsNavGroup[] = [
  {
    label: 'Личное',
    description: 'Только ваш аккаунт',
    icon: User,
    items: [navItem('personal', User)],
  },
  {
    label: 'Доступ',
    description: 'Учётные записи и защита входа',
    adminOnly: true,
    icon: Shield,
    items: [
      navItem('users', Users, { settingsTab: 'users' }),
      navItem('security', Shield, { settingsTab: 'security' }),
    ],
  },
  {
    label: 'VPN',
    description: 'Профили клиентов и службы',
    adminOnly: true,
    icon: Router,
    items: [
      navItem('config_delivery', Router),
      navItem('maintenance', Wrench, { settingsTab: 'maintenance' }),
    ],
  },
  {
    label: 'Сервер',
    description: 'Сайт, копии и нагрузка',
    adminOnly: true,
    icon: Server,
    items: [
      navItem('vpn_network', Globe, { settingsTab: 'vpn_network' }),
      navItem('backup', Archive, { settingsTab: 'backup' }),
      navItem('monitoring', Activity, { settingsTab: 'monitoring' }),
    ],
  },
  {
    label: 'Панель',
    description: 'Уведомления, функции и обновления',
    adminOnly: true,
    icon: Puzzle,
    items: [
      navItem('panel_notify', Bell),
      navItem('modules', Puzzle),
      navItem('updates', Download, { settingsTab: 'updates' }),
      navItem('panel_ops', RefreshCw, { settingsTab: 'panel_ops' }),
      navItem('tests', FlaskConical, { settingsTab: 'tests' }),
      navItem('support', Heart),
    ],
  },
]

/** Section → icon map, derived from the nav groups so hub and sidebar can't drift apart. */
const SECTION_ICONS: Record<SettingsSection, LucideIcon> = SETTINGS_NAV_GROUPS.reduce(
  (acc, group) => {
    for (const item of group.items) acc[item.id] = item.icon
    return acc
  },
  {} as Record<SettingsSection, LucideIcon>,
)

/** Icon for a settings section (used by the section header). */
export function getSectionIcon(section: SettingsSection): LucideIcon {
  return SECTION_ICONS[section]
}

function isNavItemVisible(
  item: SettingsNavItem,
  group: SettingsNavGroup,
  isAdmin: boolean,
  isTabEnabled: (tab: string) => boolean,
  isModuleEnabled: (key: string) => boolean,
): boolean {
  if ((group.adminOnly || item.adminOnly) && !isAdmin) return false
  if (item.id === 'config_delivery') {
    return isModuleEnabled('qr_downloads')
  }
  if (item.settingsTab && !isTabEnabled(item.settingsTab)) return false
  return true
}

export function getVisibleNavGroups(
  isAdmin: boolean,
  isTabEnabled: (tab: string) => boolean,
  isModuleEnabled: (key: string) => boolean = () => true,
): SettingsNavGroup[] {
  return SETTINGS_NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) =>
      isNavItemVisible(item, group, isAdmin, isTabEnabled, isModuleEnabled),
    ),
  })).filter((group) => group.items.length > 0)
}

export function filterNavGroupsByQuery(
  groups: SettingsNavGroup[],
  query: string,
): SettingsNavGroup[] {
  const q = query.trim().toLowerCase()
  if (!q) return groups
  return groups
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) =>
          item.label.toLowerCase().includes(q) ||
          item.description.toLowerCase().includes(q),
      ),
    }))
    .filter((group) => group.items.length > 0)
}

export function isValidSettingsSection(section: string | undefined): section is SettingsSection {
  if (!section) return false
  return SETTINGS_NAV_GROUPS.some((group) => group.items.some((item) => item.id === section))
}

export function isSectionAvailable(
  section: SettingsSection,
  isAdmin: boolean,
  isTabEnabled: (tab: string) => boolean,
  isModuleEnabled: (key: string) => boolean = () => true,
): boolean {
  for (const group of SETTINGS_NAV_GROUPS) {
    for (const item of group.items) {
      if (item.id !== section) continue
      return isNavItemVisible(item, group, isAdmin, isTabEnabled, isModuleEnabled)
    }
  }
  return false
}
