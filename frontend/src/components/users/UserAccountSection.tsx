import { copyText } from '@/lib/clipboard'
import { useState } from 'react'
import { Copy, Link2Off, LogIn, Phone, StickyNote, Trash2 } from 'lucide-react'
import { createUserTelegramLinkCode } from '@/api/users'
import { useNotifications } from '@/context/NotificationContext'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import type { UserProvisionSummary, UserUpdatePayload } from '@/types'
import UserSection from './UserSection'

interface UserAccountSectionProps {
  user: UserProvisionSummary
  onSave: (
    id: number,
    data: Partial<UserUpdatePayload>,
    message?: string,
  ) => boolean | void | Promise<boolean | void>
  onDelete: (user: UserProvisionSummary, options?: { deleteConfigs?: boolean }) => void
}

export default function UserAccountSection({ user, onSave, onDelete }: UserAccountSectionProps) {
  const { error: notifyError, success } = useNotifications()
  const [panelLogin, setPanelLogin] = useState(Boolean(user.panel_login_enabled))
  const [password, setPassword] = useState('')
  const [linkCode, setLinkCode] = useState<string | null>(null)
  const [linkCodeLoading, setLinkCodeLoading] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleteConfigs, setDeleteConfigs] = useState(true)
  const [unlinkOpen, setUnlinkOpen] = useState(false)
  const [note, setNote] = useState(user.note ?? '')

  const hasPlan = Boolean(user.client_base_name)

  const hasChanges = panelLogin !== Boolean(user.panel_login_enabled) || password.trim().length > 0

  const handleSave = async () => {
    const updates: Partial<UserUpdatePayload> = {}
    if (panelLogin !== Boolean(user.panel_login_enabled)) updates.panel_login_enabled = panelLogin
    if (password.trim().length > 0) updates.password = password.trim()
    if (Object.keys(updates).length === 0) return
    const ok = await onSave(user.id, updates)
    if (ok !== false && updates.password) setPassword('')
  }

  const handleCreateLinkCode = async () => {
    setLinkCodeLoading(true)
    try {
      const data = await createUserTelegramLinkCode(user.id)
      setLinkCode(data.code)
      success(
        `Команда привязки: /link ${data.code} (действует ${Math.round(data.expires_in_seconds / 60)} мин.)`,
      )
    } catch (err) {
      notifyError(err instanceof Error ? err.message : 'Ошибка создания кода')
    } finally {
      setLinkCodeLoading(false)
    }
  }

  const handleCopyLinkCode = async () => {
    if (!linkCode) return
    try {
      if (!(await copyText(`/link ${linkCode}`))) throw new Error('copy')
      success('Команда /link скопирована')
    } catch {
      notifyError('Не удалось скопировать код')
    }
  }

  const handleUnlink = () => {
    onSave(user.id, { telegram_id: '' }, 'Telegram отвязан')
    setUnlinkOpen(false)
  }

  const handleDelete = () => {
    onDelete(user, { deleteConfigs })
    setDeleteOpen(false)
  }

  const openDelete = () => {
    setDeleteConfigs(true)
    setDeleteOpen(true)
  }

  const handleSaveNote = () => {
    onSave(user.id, { note: note.trim() ? note.trim() : null }, 'Заметка сохранена')
  }

  return (
    <div className="space-y-3">
      <UserSection
        icon={LogIn}
        title="Вход в панель"
        description="Доступ абонента к админ-панели — не влияет на конфиги и Telegram."
      >
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-3 rounded-lg border bg-muted/20 px-3 py-2.5">
            <div className="space-y-0.5">
              <Label htmlFor="accountPanelLogin">Разрешить вход в панель</Label>
              <p className="text-xs text-muted-foreground">
                Выкл. — абонент не сможет войти под своим логином
              </p>
            </div>
            <Switch
              id="accountPanelLogin"
              checked={panelLogin}
              onCheckedChange={(next) => {
                setPanelLogin(next)
                if (!next) setPassword('')
              }}
            />
          </div>
          {panelLogin ? (
            <div className="space-y-1.5 rounded-lg border bg-muted/20 px-3 py-2.5">
              <Label htmlFor="accountPassword">Сброс пароля</Label>
              <Input
                id="accountPassword"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Новый пароль (минимум 4 символа)"
                className="h-9"
              />
              <p className="text-xs text-muted-foreground">
                Оставьте пустым, чтобы не менять пароль
              </p>
            </div>
          ) : (
            <p className="rounded-lg border border-dashed bg-muted/10 px-3 py-2.5 text-xs text-muted-foreground">
              Вход в панель выключен — пароль не нужен. Включите вход, чтобы задать новый.
            </p>
          )}
          <Button type="button" onClick={() => void handleSave()} disabled={!hasChanges} title={!hasChanges ? 'Нет изменений' : undefined}>
            Сохранить
          </Button>
        </div>
      </UserSection>

      <UserSection
        icon={StickyNote}
        title="Заметка"
        description="Внутренняя заметка администратора — видна только в панели."
      >
        <div className="space-y-2">
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            rows={3}
            maxLength={2000}
            placeholder="Например: оплатил до 1 декабря, VIP…"
            className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
          />
          <p className="text-xs text-muted-foreground">До 2000 символов</p>
          <Button type="button" onClick={handleSaveNote}>
            Сохранить заметку
          </Button>
        </div>
      </UserSection>

      <UserSection
        icon={Phone}
        title="Привязка Telegram"
        description={
          user.telegram_id
            ? 'Telegram привязан. Код для перепривязки — команда /link в боте, 10 минут.'
            : 'Код для команды /link в боте. Действует 10 минут.'
        }
      >
        <div className="space-y-3">
          {user.telegram_id ? (
            <div className="rounded-lg border bg-muted/20 px-3 py-2.5">
              <p className="text-xs text-muted-foreground">Привязанный Telegram ID</p>
              <p className="font-mono text-sm font-medium">{user.telegram_id}</p>
            </div>
          ) : null}
          <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            onClick={handleCreateLinkCode}
            disabled={linkCodeLoading}
            className="w-full sm:w-auto"
          >
            {linkCodeLoading ? (
              'Создание…'
            ) : (
              <>
                <Phone size={15} /> {user.telegram_id ? 'Перепривязать' : 'Получить код'}
              </>
            )}
          </Button>
          {user.telegram_id ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => setUnlinkOpen(true)}
              className="w-full sm:w-auto"
            >
              <Link2Off size={15} /> Отвязать
            </Button>
          ) : null}
          </div>
          {linkCode && (
            <div className="flex items-center justify-between gap-2 rounded-lg border bg-muted/20 px-3 py-2.5">
              <span className="font-mono text-sm font-medium">/link {linkCode}</span>
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-8 w-8"
                  onClick={() => void handleCopyLinkCode()}
                  aria-label="Скопировать команду привязки"
                  title="Скопировать"
                >
                  <Copy size={14} />
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => setLinkCode(null)}>
                  Скрыть
                </Button>
              </div>
            </div>
          )}
        </div>
      </UserSection>

      <UserSection
        icon={Trash2}
        tone="danger"
        title="Удаление аккаунта"
        description={
          hasPlan
            ? 'Абонент будет удалён. Конфиги по плану панель удалит на серверах, конфиги вне плана перейдут вам заблокированными.'
            : 'Абонент будет удалён без возможности восстановления. Что делать с конфигами на серверах — выберите при подтверждении.'
        }
      >
        <Button
          type="button"
          variant="destructive"
          onClick={openDelete}
          className="w-full sm:w-auto"
        >
          <Trash2 size={15} />
          Удалить абонента
        </Button>
      </UserSection>

      <ConfirmDialog
        open={unlinkOpen}
        onOpenChange={setUnlinkOpen}
        title="Отвязать Telegram?"
        description={
          <>
            У аккаунта «<strong>{user.username}</strong>» отвяжется Telegram ID{' '}
            <strong>{user.telegram_id}</strong>. Бот перестанет ему писать, вход через Telegram
            пропадёт.
          </>
        }
        confirmLabel="Отвязать"
        destructive
        onConfirm={handleUnlink}
      />

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="Удалить пользователя?"
        description={
          <>
            Аккаунт «<strong>{user.username}</strong>» будет удалён без возможности восстановления.
            {hasPlan
              ? ' Конфиги по плану панель удалит на серверах, конфиги вне плана перейдут вам заблокированными.'
              : null}
          </>
        }
        confirmLabel="Удалить"
        destructive
        onConfirm={handleDelete}
      >
        {hasPlan ? null : (
          <div className="flex items-start gap-3 rounded-lg border bg-muted/20 px-3 py-2.5">
            <Checkbox
              id="deleteUserConfigs"
              checked={deleteConfigs}
              onCheckedChange={setDeleteConfigs}
              aria-label="Удалить конфиги с серверов"
              className="mt-0.5"
            />
            <div className="space-y-0.5">
              <label htmlFor="deleteUserConfigs" className="text-sm font-medium">
                Удалить конфиги с серверов
              </label>
              <p className="text-xs text-muted-foreground">
                {deleteConfigs
                  ? 'Клиенты и профили будут удалены на их серверах. Если сервер недоступен, доступ закроется сразу, а удаление закончится, когда сервер ответит.'
                  : 'Конфиги останутся на серверах и перейдут вам. Если доступ абонента закрыт, они останутся заблокированными.'}
              </p>
            </div>
          </div>
        )}
      </ConfirmDialog>
    </div>
  )
}
