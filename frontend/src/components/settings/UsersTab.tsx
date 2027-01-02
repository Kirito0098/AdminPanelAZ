import { FormEvent, useEffect, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Save, Shield, User, UserPlus, Users } from 'lucide-react'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import UserHistorySection from '@/components/users/UserHistorySection'
import PanelAccountList from './PanelAccountList'
import { ApiError, updateUser } from '@/api/client'
import AppDialog from '@/components/shared/AppDialog'
import ToggleRow from '@/components/settings/ToggleRow'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { ROLE_HINTS, ROLE_LABELS } from '@/components/settings/settingsLabels'
import { PASSWORD_POLICY_HINT, newPasswordError } from '@/lib/passwordPolicy'
import { cn } from '@/lib/utils'
import type { User as PanelUser, UserRole, UserUpdatePayload } from '@/types'

interface UsersTabProps {
  users: PanelUser[]
  loading?: boolean
  loadError?: string | null
  onReload?: () => void
  currentUserId?: number
  newUsername: string
  newPassword: string
  newRole: UserRole
  onNewUsernameChange: (value: string) => void
  onNewPasswordChange: (value: string) => void
  onNewRoleChange: (role: UserRole) => void
  onCreateUser: (e: FormEvent) => void | Promise<void>
  onDeleteUser: (id: number, name: string) => void
}

const ROLE_OPTIONS: { id: UserRole; icon: LucideIcon }[] = [
  { id: 'user', icon: User },
  { id: 'admin', icon: Shield },
]

function RoleBadge({ role }: { role: UserRole }) {
  return (
    <Badge variant={role === 'admin' ? 'default' : 'secondary'} className="shrink-0 text-[10px] font-medium">
      {ROLE_LABELS[role] ?? role}
    </Badge>
  )
}

function UserAvatar({ username, size = 'md' }: { username: string; size?: 'sm' | 'md' }) {
  const letter = (username.trim()[0] || '?').toUpperCase()
  return (
    <div
      className={cn(
        'flex shrink-0 items-center justify-center rounded-lg bg-primary/15 font-semibold text-primary',
        size === 'sm' ? 'h-8 w-8 text-xs' : 'h-9 w-9 text-sm',
      )}
    >
      {letter}
    </div>
  )
}

export default function UsersTab({
  users,
  loading = false,
  loadError,
  onReload,
  currentUserId,
  newUsername,
  newPassword,
  newRole,
  onNewUsernameChange,
  onNewPasswordChange,
  onNewRoleChange,
  onCreateUser,
  onDeleteUser,
}: UsersTabProps) {
  const { success, error: notifyError } = useNotifications()
  const { isEnabled } = useFeatureModules()
  const provisioningOn = isEnabled('user_provisioning')
  const [createOpen, setCreateOpen] = useState(false)
  const [activeEditor, setActiveEditor] = useState<PanelUser | null>(null)
  const [draftRole, setDraftRole] = useState<UserRole>('user')
  const [draftTelegramId, setDraftTelegramId] = useState('')
  const [draftActive, setDraftActive] = useState(true)
  const [draftPanelLogin, setDraftPanelLogin] = useState(true)
  const [draftPassword, setDraftPassword] = useState('')
  const [savingUser, setSavingUser] = useState(false)
  const [usersList, setUsersList] = useState(users)

  useEffect(() => {
    setUsersList(users)
  }, [users])

  const [creating, setCreating] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  useEffect(() => {
    if (submitted && !newUsername && !newPassword) {
      setCreateOpen(false)
      setSubmitted(false)
      onNewRoleChange('user')
    }
  }, [submitted, newUsername, newPassword, onNewRoleChange])
  const closeCreate = () => {
    if (creating) return
    setCreateOpen(false)
    setSubmitted(false)
    onNewPasswordChange('')
    onNewUsernameChange('')
    onNewRoleChange('user')
  }
  const closeEditor = () => {
    if (!savingUser) {
      setDraftPassword('')
      setActiveEditor(null)
    }
  }
  const openUserEditor = (user: PanelUser) => {
    setActiveEditor(user)
    setDraftRole(user.role)
    setDraftTelegramId(user.telegram_id || '')
    setDraftActive(user.is_active)
    setDraftPanelLogin(user.panel_login_enabled !== false)
    setDraftPassword('')
  }

  const saveUser = async () => {
    if (!activeEditor) return
    const password = draftPassword.trim()
    if (password) {
      const passwordError = newPasswordError(password)
      if (passwordError) {
        notifyError(passwordError)
        return
      }
    }
    setSavingUser(true)
    try {
      const payload: UserUpdatePayload = {}
      if (draftRole !== activeEditor.role) payload.role = draftRole
      if (draftTelegramId.trim() !== (activeEditor.telegram_id || '')) payload.telegram_id = draftTelegramId.trim()
      if (activeEditor.id !== currentUserId) {
        if (draftActive !== activeEditor.is_active) payload.is_active = draftActive
        if (draftPanelLogin !== (activeEditor.panel_login_enabled !== false))
          payload.panel_login_enabled = draftPanelLogin
      }
      if (password && activeEditor.id !== currentUserId && draftPanelLogin) payload.password = password
      if (!Object.keys(payload).length) {
        closeEditor()
        return
      }
      const updated = await updateUser(activeEditor.id, payload)
      setUsersList((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
      if (updated.role !== 'admin' && updated.panel_login_enabled === false) {
        success(`Данные «${updated.username}» сохранены. Вернуть доступ можно через фильтр «Вход отключён».`)
      } else {
        success(`Данные «${updated.username}» сохранены`)
      }
      setDraftPassword('')
      setActiveEditor(null)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения пользователя')
    } finally {
      setSavingUser(false)
    }
  }

  return (
    <div className="space-y-4">
      <PanelAccountList
        key={currentUserId}
        users={usersList}
        loading={loading}
        error={loadError}
        reload={onReload}
        current={currentUserId}
        create={() => setCreateOpen(true)}
        edit={openUserEditor}
        remove={onDeleteUser}
        subscribers={provisioningOn}
      />
      {createOpen && (
        <AppDialog
          open
          onOpenChange={(v) => {
            if (!v) closeCreate()
          }}
          title="Новый пользователь"
          description="Учётная запись для входа в панель"
          icon={UserPlus}
        >
          <form
            noValidate
            onSubmit={async (e) => {
              e.preventDefault()
              if (creating) return
              setCreating(true)
              try {
                await onCreateUser(e)
                setSubmitted(true)
              } finally {
                setCreating(false)
              }
            }}
            className="space-y-3"
          >
            <div className="grid gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="newUsername">Логин</Label>
                <Input
                  id="newUsername"
                  disabled={creating}
                  value={newUsername}
                  onChange={(e) => onNewUsernameChange(e.target.value)}
                  placeholder="username"
                  autoComplete="off"
                  className="h-9"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="newPassword">Пароль</Label>
                <Input
                  id="newPassword"
                  disabled={creating}
                  type="password"
                  value={newPassword}
                  onChange={(e) => onNewPasswordChange(e.target.value)}
                  autoComplete="new-password"
                  className="h-9"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="newRole">Роль</Label>
                <select
                  id="newRole"
                  disabled={creating}
                  value={newRole}
                  onChange={(e) => onNewRoleChange(e.target.value as UserRole)}
                  className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 sm:min-w-[10rem]"
                >
                  {ROLE_OPTIONS.map(({ id }) => (
                    <option key={id} value={id}>
                      {ROLE_LABELS[id]}
                    </option>
                  ))}
                </select>
              </div>
              <Button
                type="submit"
                disabled={creating || !newPassword || !newUsername.trim()}
                size="sm"
                className="h-9 gap-1.5"
              >
                <UserPlus size={15} />
                Создать
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              {ROLE_HINTS[newRole]} {PASSWORD_POLICY_HINT}
            </p>
          </form>
        </AppDialog>
      )}
      <AppDialog
        open={activeEditor !== null}
        onOpenChange={(open) => {
          if (!open) closeEditor()
        }}
        title={activeEditor ? `Пользователь: ${activeEditor.username}` : 'Пользователь'}
        description="Роль, вход в панель и привязка Telegram"
        icon={Users}
        size="lg"
        className="pa-dialog"
        bodyClassName="px-5 py-4"
        footer={
          <>
            <Button variant="outline" onClick={closeEditor} disabled={savingUser}>
              Отмена
            </Button>
            <Button onClick={() => void saveUser()} disabled={savingUser}>
              <Save size={16} />
              {savingUser ? 'Сохранение...' : 'Сохранить'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {activeEditor && (
            <div className="flex items-center gap-3 rounded-lg border border-border/70 bg-muted/20 px-3 py-2.5">
              <UserAvatar username={activeEditor.username} />
              <div className="min-w-0">
                <p className="font-medium leading-tight">{activeEditor.username}</p>
                <div className="mt-1">
                  <RoleBadge role={draftRole} />
                </div>
              </div>
            </div>
          )}

          <Tabs defaultValue="main" key={activeEditor?.id}>
            <TabsList className="h-auto flex flex-wrap">
              <TabsTrigger value="main">Основное</TabsTrigger>
              <TabsTrigger value="security">Безопасность</TabsTrigger>
              <TabsTrigger value="history">История</TabsTrigger>
            </TabsList>
            <TabsContent value="main" className="space-y-4">
              <div className="space-y-2 rounded-lg border border-border/70 bg-muted/20 p-3">
                <Label>Роль</Label>
                <div className="flex flex-wrap gap-2">
                  {ROLE_OPTIONS.map(({ id, icon: Icon }) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setDraftRole(id)}
                      aria-pressed={draftRole === id}
                      disabled={savingUser}
                      className={cn(
                        'inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium transition-all',
                        draftRole === id
                          ? 'border-primary/40 bg-primary/10 text-primary ring-1 ring-primary/20'
                          : 'hover:border-muted-foreground/30 hover:bg-muted/50',
                      )}
                    >
                      <Icon size={14} />
                      {ROLE_LABELS[id]}
                    </button>
                  ))}
                </div>
                <p className="text-xs leading-relaxed text-muted-foreground">{ROLE_HINTS[draftRole]}</p>
                {activeEditor && draftRole !== activeEditor.role && (
                  <p className="text-xs text-primary">
                    {draftRole === 'admin'
                      ? 'Будет предоставлен полный доступ к управлению панелью.'
                      : activeEditor.id === currentUserId
                        ? 'Вы лишитесь доступа к настройкам администратора.'
                        : 'Права администратора будут сняты.'}
                  </p>
                )}
              </div>

              <div className="space-y-1.5 rounded-lg border border-border/70 bg-muted/20 p-3">
                <Label htmlFor="editTelegramId">Telegram ID</Label>
                <Input
                  id="editTelegramId"
                  disabled={savingUser}
                  value={draftTelegramId}
                  onChange={(e) => setDraftTelegramId(e.target.value)}
                  placeholder="123456789"
                  className="font-mono"
                />
                <p className="text-xs text-muted-foreground">
                  Пусто — снять привязку. Один ID нельзя назначить двум пользователям.
                </p>
              </div>

              <ToggleRow
                id="editActive"
                label="Активность"
                description={
                  activeEditor?.id === currentUserId
                    ? 'Свою учётную запись отключить нельзя — попросите другого администратора.'
                    : 'Выкл. — учётная запись отключена, активные сессии завершаются.'
                }
                checked={draftActive}
                disabled={savingUser || activeEditor?.id === currentUserId}
                onCheckedChange={setDraftActive}
              />

              <ToggleRow
                id="editPanelLogin"
                label="Вход в панель"
                description="Выкл. — войти в панель под этим логином нельзя."
                checked={draftPanelLogin}
                disabled={savingUser || activeEditor?.id === currentUserId}
                onCheckedChange={(next) => {
                  setDraftPanelLogin(next)
                  if (!next) setDraftPassword('')
                }}
              />
            </TabsContent>
            <TabsContent value="security" className="space-y-4">
              <p>Двухфакторная аутентификация · {activeEditor?.totp_enabled ? 'Включена' : 'Выключена'}</p>
              {activeEditor?.id === currentUserId ? (
                <p className="rounded-lg border border-dashed border-border/70 bg-muted/10 p-3 text-xs text-muted-foreground">
                  Свой пароль меняется в «Моём профиле» — с вводом текущего пароля.
                </p>
              ) : draftPanelLogin ? (
                <div className="space-y-1.5 rounded-lg border border-border/70 bg-muted/20 p-3">
                  <Label htmlFor="editPassword">Сброс пароля</Label>
                  <Input
                    id="editPassword"
                    disabled={savingUser}
                    type="password"
                    value={draftPassword}
                    onChange={(e) => setDraftPassword(e.target.value)}
                    placeholder="Новый пароль"
                    autoComplete="new-password"
                    className="h-9"
                  />
                  <p className="text-xs text-muted-foreground">
                    Оставьте пустым, чтобы не менять пароль. {PASSWORD_POLICY_HINT}
                  </p>
                </div>
              ) : (
                <p className="rounded-lg border border-dashed border-border/70 bg-muted/10 p-3 text-xs text-muted-foreground">
                  Вход в панель выключен — пароль не нужен. Включите вход, чтобы задать новый.
                </p>
              )}
            </TabsContent>
            <TabsContent value="history">{activeEditor && <UserHistorySection userId={activeEditor.id} />}</TabsContent>
          </Tabs>
        </div>
      </AppDialog>
    </div>
  )
}
