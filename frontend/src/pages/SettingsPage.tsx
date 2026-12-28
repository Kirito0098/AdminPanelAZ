import { FormEvent, useEffect, useMemo, useState } from 'react'
import { Lock, Save, Settings, User as UserIcon } from 'lucide-react'
import { Navigate, NavLink, useParams } from 'react-router-dom'
import { ApiError, changePassword, createUser, getSettings, getUsers } from '@/api/client'
import { deleteProvisionedUser } from '@/api/users'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import EmptyState from '@/components/ui/EmptyState'
import { Button } from '@/components/ui/button'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import MobileSettingsSectionPicker from '@/components/settings/MobileSettingsSectionPicker'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import { PANEL_USER_DELETE_CONFIG_WARNING, panelUserDeleteResultMessage } from '@/lib/panelUserDelete'
import { newPasswordError } from '@/lib/passwordPolicy'
import BackupTab from '@/components/settings/BackupTab'
import BellNotifyMatrix from '@/components/settings/BellNotifyMatrix'
import ConfigDeliveryTab from '@/components/settings/ConfigDeliveryTab'
import FeatureTogglesTab from '@/components/settings/FeatureTogglesTab'
import MaintenanceTab from '@/components/settings/MaintenanceTab'
import MonitoringTab from '@/components/settings/MonitoringTab'
import PersonalTab from '@/components/settings/PersonalTab'
import SecurityTab from '@/components/settings/SecurityTab'
import {
  getSectionIcon,
  getVisibleNavGroups,
  isSectionAvailable,
  isValidSettingsSection,
  type SettingsSection,
} from '@/components/settings/SettingsNav'
import { SettingsSectionHeader } from '@/components/settings/SettingsChrome'
import SettingsSectionBrowser from '@/components/settings/SettingsSectionBrowser'
import { getSectionMeta } from '@/components/settings/settingsLabels'
import PanelOpsTab from '@/components/settings/PanelOpsTab'
import DiagnosticsTabs from '@/components/settings/DiagnosticsTabs'
import SupportTab from '@/components/settings/SupportTab'
import UpdatesTab from '@/components/settings/UpdatesTab'
import UsersTab from '@/components/settings/UsersTab'
import VpnNetworkTab from '@/components/settings/VpnNetworkTab'
import { NodeBadge } from '@/components/NodeSelector'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useTheme } from '@/context/ThemeContext'
import type { AppSettings, User, UserRole } from '@/types'

export default function SettingsPage() {
  const { section: sectionParam } = useParams<{ section?: string }>()
  const { user } = useAuth()
  const { isSettingsTabEnabled, isEnabled } = useFeatureModules()
  const { activeNode, loading: nodeLoading } = useNode()
  const { theme, setTheme } = useTheme()
  const { success, error: notifyError } = useNotifications()
  const { startGlobal, doneGlobal } = useProgress()
  const { confirm, dialogProps } = useConfirmDialog()
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [users, setUsers] = useState<User[]>([])
  const [usersLoading, setUsersLoading] = useState(true)
  const [usersError, setUsersError] = useState<string | null>(null)
  const [usersReload, setUsersReload] = useState(0)
  const [newUsername, setNewUsername] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newRole, setNewRole] = useState<UserRole>('user')
  const [currentPwd, setCurrentPwd] = useState('')
  const [newPwd, setNewPwd] = useState('')
  const isAdmin = user?.role === 'admin'

  const activeSection = useMemo((): SettingsSection | null => {
    if (!sectionParam) return null
    if (!isValidSettingsSection(sectionParam)) return null
    if (!isSectionAvailable(sectionParam, isAdmin, isSettingsTabEnabled, isEnabled)) return null
    return sectionParam
  }, [sectionParam, isAdmin, isSettingsTabEnabled, isEnabled])

  const visibleGroups = useMemo(
    () => getVisibleNavGroups(isAdmin, isSettingsTabEnabled, isEnabled),
    [isAdmin, isSettingsTabEnabled, isEnabled],
  )

  // GET /settings reads active-node config files — only maintenance uses the parent payload.
  // Users are panel-wide. Personal and other tabs self-fetch; skip reloads on node switch.
  useEffect(() => {
    if (activeSection !== 'maintenance' || nodeLoading) return
    let cancelled = false
    const loadNodeSettings = async () => {
      startGlobal()
      try {
        const s = await getSettings()
        if (!cancelled) setSettings(s)
      } catch (err) {
        if (!cancelled) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки настроек')
        }
      } finally {
        doneGlobal()
      }
    }
    void loadNodeSettings()
    return () => {
      cancelled = true
    }
  }, [activeSection, nodeLoading, activeNode?.id, user?.role, startGlobal, doneGlobal, notifyError])

  useEffect(() => {
    if (!isAdmin || activeSection !== 'users') return
    let cancelled = false
    const loadUsersList = async () => {
      try {
        const list = await getUsers()
        if (cancelled) return
        setUsers(list)
        setUsersError(null)
      } catch (err) {
        if (!cancelled) setUsersError(err instanceof ApiError ? err.message : 'Ошибка загрузки пользователей')
      } finally {
        if (!cancelled) setUsersLoading(false)
      }
    }
    void loadUsersList()
    return () => {
      cancelled = true
    }
  }, [activeSection, isAdmin, user?.role, usersReload])

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault()
    const createdName = newUsername.trim()
    if (!createdName) {
      notifyError('Укажите логин')
      return
    }
    if (!newPassword) {
      notifyError('Укажите пароль')
      return
    }
    const createPasswordError = newPasswordError(newPassword)
    if (createPasswordError) {
      notifyError(createPasswordError)
      return
    }
    try {
      await createUser({ username: createdName, password: newPassword, role: newRole })
      setNewUsername('')
      setNewPassword('')
      setUsers(await getUsers())
      success(`Пользователь «${createdName}» создан`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка создания пользователя')
    }
  }

  const handleDeleteUser = (id: number, name: string) => {
    confirm({
      title: 'Удалить пользователя?',
      description: (
        <>
          Учётная запись «<strong>{name}</strong>» будет удалена без возможности восстановления.{' '}
          {PANEL_USER_DELETE_CONFIG_WARNING}
        </>
      ),
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: async () => {
        try {
          const result = await deleteProvisionedUser(id)
          setUsers(await getUsers())
          success(panelUserDeleteResultMessage(result?.message, name))
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления')
        }
      },
    })
  }

  const handleChangePassword = async (e: FormEvent) => {
    e.preventDefault()
    if (!currentPwd) {
      notifyError('Укажите текущий пароль')
      return
    }
    if (!newPwd) {
      notifyError('Введите пароль')
      return
    }
    const passwordError = newPasswordError(newPwd)
    if (passwordError) {
      notifyError(passwordError)
      return
    }
    try {
      await changePassword(currentPwd, newPwd)
      setCurrentPwd('')
      setNewPwd('')
      success('Пароль изменён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка смены пароля')
    }
  }

  if (sectionParam === 'cloudflare') {
    return <Navigate to="/settings/vpn_network?tab=cloudflare" replace />
  }

  // Уведомления разделились: Telegram — на /telegram, матрица колокольчика — panel_notify.
  if (sectionParam === 'notifications') {
    return <Navigate to="/settings/panel_notify" replace />
  }

  if (sectionParam && !activeSection) {
    if (!isValidSettingsSection(sectionParam)) {
      return <Navigate to="/settings" replace />
    }
    const unavailableMeta = getSectionMeta(sectionParam)
    return (
      <div className="flex flex-col gap-6 orientation-compact-settings-page">
        <HaReplicaBanner />
        <PageSectionHeader
          icon={Settings}
          title={unavailableMeta.title}
          description="Раздел недоступен для вашей учётной записи"
          docsHref={DOCS.settings}
        />
        <EmptyState
          icon={Lock}
          title={isAdmin ? 'Раздел недоступен' : 'Раздел доступен администратору'}
          description={
            isAdmin
              ? 'Раздел отключён в «Разделах панели» или недоступен на активном узле.'
              : 'Этот раздел открывается только под учётной записью администратора.'
          }
          action={
            <Button asChild>
              <NavLink to="/settings">Все настройки</NavLink>
            </Button>
          }
        />
      </div>
    )
  }

  if (!sectionParam) {
    return (
      <div className="flex flex-col gap-6 orientation-compact-settings-page">
        <HaReplicaBanner />
        <PageSectionHeader
          icon={isAdmin ? Settings : UserIcon}
          title={isAdmin ? 'Настройки' : 'Мой профиль'}
          titleAddon={<NodeBadge name={activeNode?.name ?? settings?.node_name} status={activeNode?.status} />}
          description={
            isAdmin
              ? 'Профиль, доступ, VPN и работа панели — выберите раздел'
              : 'Тема, пароль, Telegram и дополнительная защита при входе'
          }
          docsHref={isAdmin ? DOCS.settings : DOCS.profile}
        />
        <SettingsSectionBrowser groups={visibleGroups} variant="hub" />
      </div>
    )
  }

  const section = activeSection as SettingsSection
  const sectionMeta = getSectionMeta(section)

  const renderSection = () => {
    switch (section) {
      case 'personal':
        return (
          <PersonalTab
            theme={theme}
            onThemeChange={setTheme}
            currentPwd={currentPwd}
            newPwd={newPwd}
            onCurrentPwdChange={setCurrentPwd}
            onNewPwdChange={setNewPwd}
            onChangePassword={handleChangePassword}
          />
        )
      case 'users':
        return (
          <UsersTab
            users={users}
            loading={usersLoading}
            loadError={usersError}
            onReload={() => setUsersReload((n) => n + 1)}
            currentUserId={user?.id}
            newUsername={newUsername}
            newPassword={newPassword}
            newRole={newRole}
            onNewUsernameChange={setNewUsername}
            onNewPasswordChange={setNewPassword}
            onNewRoleChange={setNewRole}
            onCreateUser={handleCreateUser}
            onDeleteUser={handleDeleteUser}
          />
        )
      case 'security':
        return <SecurityTab />
      case 'config_delivery':
        return <ConfigDeliveryTab />
      case 'maintenance':
        return <MaintenanceTab settings={settings} />
      case 'backup':
        return <BackupTab />
      case 'monitoring':
        return <MonitoringTab />
      case 'panel_notify':
        return <BellNotifyMatrix />
      case 'modules':
        return <FeatureTogglesTab />
      case 'updates':
        return <UpdatesTab />
      case 'panel_ops':
        return <PanelOpsTab />
      case 'tests':
        return <DiagnosticsTabs />
      case 'support':
        return <SupportTab />
      case 'vpn_network':
        return <VpnNetworkTab />
    }
  }

  return (
    <div className="flex flex-col gap-6 orientation-compact-settings-page">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <HaReplicaBanner />

      <div className="flex items-center justify-between gap-3 lg:hidden">
        <div className="min-w-0 flex-1">
          <MobileSettingsSectionPicker value={section} />
        </div>
        <NavLink
          to="/settings"
          className="shrink-0 text-xs font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        >
          Все настройки
        </NavLink>
      </div>

      <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:gap-8">
        <aside className="hidden w-56 shrink-0 lg:sticky lg:top-[4.5rem] lg:block">
          <SettingsSectionBrowser groups={visibleGroups} variant="nav" activeSection={section} />
        </aside>

        <div className="min-w-0 flex-1 space-y-4 orientation-compact-settings-section">
          <SettingsSectionHeader
            icon={getSectionIcon(section)}
            title={sectionMeta.title}
            description={sectionMeta.description}
            hint={sectionMeta.hint}
            docsHref={sectionMeta.docsHref}
          />
          <p className="flex items-start gap-1.5 px-1 text-[11px] text-muted-foreground">
            <Save size={12} className="mt-0.5 shrink-0" aria-hidden />
            <span>{sectionMeta.saveModeHint}</span>
          </p>
          {renderSection()}
        </div>
      </div>
    </div>
  )
}
