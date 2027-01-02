import DeleteImpact from '@/components/users/DeleteImpact'
import { SettingsDesk, SettingsTitle } from '@/components/settings/SettingsDesk'
import { FormEvent, useEffect, useMemo, useState } from 'react'
import { Lock, Settings } from 'lucide-react'
import { Navigate, NavLink, useParams, useSearchParams } from 'react-router-dom'
import {
  ApiError,
  changePassword,
  createUser,
  previewUserDelete,
  type UserDeletePreview,
  deleteProvisionedUser,
  getSettings,
  getUsers,
} from '@/api/client'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import EmptyState from '@/components/ui/EmptyState'
import { Button } from '@/components/ui/button'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import { PANEL_USER_DELETE_CONFIG_WARNING, panelUserDeleteResultMessage } from '@/lib/panelUserDelete'
import { newPasswordError } from '@/lib/passwordPolicy'
import BackupTab from '@/components/settings/BackupTab'
import AlertHub from '@/components/settings/AlertHub'
import BellNotifyMatrix from '@/components/settings/BellNotifyMatrix'
import ConfigDeliveryTab from '@/components/settings/ConfigDeliveryTab'
import FeatureTogglesTab from '@/components/settings/FeatureTogglesTab'
import MaintenanceTab from '@/components/settings/MaintenanceTab'
import MonitoringTab from '@/components/settings/MonitoringTab'
import PersonalTab from '@/components/settings/PersonalTab'
import SecurityTab from '@/components/settings/SecurityTab'
import {
  getVisibleNavGroups,
  isSectionAvailable,
  isValidSettingsSection,
  type SettingsSection,
} from '@/components/settings/SettingsNav'
import { getSectionMeta } from '@/components/settings/settingsLabels'
import PanelOpsTab from '@/components/settings/PanelOpsTab'
import DiagnosticsTabs from '@/components/settings/DiagnosticsTabs'
import SupportTab from '@/components/settings/SupportTab'
import UpdatesTab from '@/components/settings/UpdatesTab'
import UsersTab from '@/components/settings/UsersTab'
import VpnNetworkTab from '@/components/settings/VpnNetworkTab'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { useTheme } from '@/context/ThemeContext'
import type { AppSettings, User, UserRole } from '@/types'

export default function SettingsPage() {
  const { section: sectionParam } = useParams<{ section?: string }>()
  const [query] = useSearchParams()
  const part = query.get('part')
  const { user } = useAuth()
  const { isSettingsTabEnabled, isEnabled } = useFeatureModules()
  const { activeNode, loading: nodeLoading } = useNode()
  const { theme, setTheme } = useTheme()
  const { success, error: notifyError } = useNotifications()
  const { startGlobal, doneGlobal, trackBackgroundTask } = useProgress()
  const [deletion, setDeletion] = useState<{
    id: number; name: string; plan: UserDeletePreview; keep: boolean; submitting?: boolean
  } | null>(null)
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

  const previewRequests = useLatestRequest(`${activeSection}:${user?.id}`)
  useEffect(() => {
    setDeletion(null)
  }, [activeSection, user?.id])

  const visibleGroups = useMemo(
    () => getVisibleNavGroups(isAdmin, isSettingsTabEnabled, isEnabled),
    [isAdmin, isSettingsTabEnabled, isEnabled],
  )

  // GET /settings reads active-node config files — only maintenance uses the parent payload.
  // Users are panel-wide. Personal and other tabs self-fetch; skip reloads on node switch.
  useEffect(() => {
    if (activeSection !== 'maintenance' || part === 'storage' || nodeLoading) return
    let cancelled = false
    setSettings(null)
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
  }, [activeSection, part, nodeLoading, activeNode?.id, user?.role, startGlobal, doneGlobal, notifyError])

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

  const handleDeleteUser = async (id: number, name: string) => {
    const current = previewRequests.begin()
    try {
      const plan = await previewUserDelete([id])
      if (!current()) return
      if (!plan.revision) {
        notifyError('Обновите панель и повторите проверку профилей.')
        return
      }
      setDeletion({ id, name, plan, keep: false })
    } catch (error) {
      if (current()) notifyError(error instanceof Error ? error.message : 'Не удалось проверить профили')
    }
  }

  const confirmDelete = async () => {
    if (!deletion || deletion.submitting) return
    const { id, name, plan, keep } = deletion
    const submitted = { ...deletion, submitting: true }
    setDeletion(submitted)
    const reload = () => setUsersReload((n) => n + 1)
    try {
      const result = await deleteProvisionedUser(id, !keep, plan.revision)
      reload()
      if (result.task_id) {
        success(`Удаление «${name}» запущено`)
        trackBackgroundTask(result.task_id, {
          onComplete: reload,
          onError: (_task, message) => {
            reload()
            notifyError(message)
          },
        })
      } else {
        success(panelUserDeleteResultMessage(result.message, name))
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления пользователя')
    } finally {
      setDeletion((current) => current === submitted ? null : current)
    }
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
        <SettingsDesk
          key={user?.id}
          groups={visibleGroups}
          admin={isAdmin}
          docs={isAdmin ? DOCS.settings : DOCS.profile}
        />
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
        return <SecurityTab part={part} publicAccessAvailable={isEnabled('qr_downloads') && isEnabled('openvpn')} />
      case 'config_delivery':
        return (
          <ConfigDeliveryTab
            key={part === "routes" ? activeNode?.id : part}
            part={isEnabled('openvpn') && (part === 'public' || part === 'routes') ? part : 'apps'}
          />
        )
      case 'maintenance':
        return <MaintenanceTab settings={settings} />
      case 'backup':
        return <BackupTab />
      case 'monitoring':
        return <AlertHub><MonitoringTab /></AlertHub>
      case 'panel_notify':
        return <AlertHub><BellNotifyMatrix /></AlertHub>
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
    <div className="sh-detail">
      {section === 'users' && deletion && (
        <ConfirmDialog
          open
          title="Удалить пользователя?"
          description={<>Учётная запись «<strong>{deletion.name}</strong>» будет удалена без возможности восстановления.</>}
          confirmLabel="Удалить"
          destructive
          loading={deletion.submitting}
          onConfirm={confirmDelete}
          onOpenChange={(open) => { if (!open) setDeletion(null) }}
        >
          {deletion.plan.planned === 0 && deletion.plan.remove > 0 && (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={deletion.keep}
                disabled={deletion.submitting}
                onChange={(event) => setDeletion({ ...deletion, keep: event.target.checked })}
              />
              Передать VPN-профили мне вместо удаления
            </label>
          )}
          {deletion.plan.remove + deletion.plan.transfer > 0 && (
            <p className="text-sm">{deletion.keep
              ? 'Действующие профили сохранят доступ. Если нужно отключить устройства, заблокируйте профили.'
              : PANEL_USER_DELETE_CONFIG_WARNING}</p>
          )}
          <DeleteImpact plan={deletion.plan} keep={deletion.keep} />
        </ConfirmDialog>
      )}
      <HaReplicaBanner />
      <SettingsTitle groups={visibleGroups} section={section} meta={sectionMeta} />
      <div className="min-w-0 space-y-4">{renderSection()}</div>
    </div>
  )
}
