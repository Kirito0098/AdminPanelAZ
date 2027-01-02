import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import TelegramPreview from './TelegramPreview'
import { History } from 'lucide-react'
import type { TelegramSettingsHook } from './useTelegramSettings'
import { useState } from 'react'
import { Bell, Send, Users, BarChart3, ChevronRight, Image as ImageIcon } from 'lucide-react'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import TelegramRecipientsPanel from '@/components/telegram/TelegramRecipientsPanel'

function Recipients({ tg, close }: { tg: TelegramSettingsHook; close: () => void }) {
  const [ids, setIds] = useState(tg.notifyRecipientIds)
  const [all, setAll] = useState(tg.recipientsAll)
  const [chats, setChats] = useState(tg.chatIds)
  function apply() {
    tg.setNotifyRecipientIds(ids)
    tg.setNotifyRecipientsAll(all)
    tg.setChatIds(chats)
    close()
  }
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <DialogContent className="nt-dialog">
        <header>
          <DialogTitle>Получатели</DialogTitle>
          <DialogDescription>Нажмите «Готово», затем «Сохранить настройки» на странице Telegram.</DialogDescription>
        </header>
        <div className="nt-scroll">
          <TelegramRecipientsPanel
            admins={tg.linkedAdmins}
            notifyRecipientIds={ids}
            onNotifyRecipientIdsChange={(v) => {
              setIds(v)
              setAll(false)
            }}
            onRecipientsAllChange={setAll}
            recipientsAll={all}
            chatIds={chats}
            onChatIdsChange={setChats}
            linkedUsersError={tg.linkedUsersError}
            onRetryLinkedUsers={() => void tg.loadUsers()}
          />
        </div>
        <footer>
          <Button variant="outline" type="button" onClick={close}>
            Отмена
          </Button>
          <Button type="button" onClick={apply}>
            Готово
          </Button>
        </footer>
      </DialogContent>
    </Dialog>
  )
}

export default function NotifyDesk({ tg, children }: { tg: TelegramSettingsHook; children: ReactNode }) {
  const [editing, edit] = useState(false)
  const dirty = tg.dirty.notify
  const list = tg.linkedAdmins.filter((a) => tg.recipientsAll || tg.notifyRecipientIds.includes(a.id))
  const names = list.map((a) => a.username)
  const archives = tg.chatIds.map((id) => tg.linkedAdmins.find((a) => a.telegram_id === id)?.username || id)
  const stale = !tg.recipientsAll && names.length < tg.notifyRecipientIds.length
  const summary = (arr: string[]) =>
    arr.length > 2
      ? arr.slice(0, 2).join(', ') + ' и ещё ' + (arr.length - 2)
      : arr.join(', ') || 'Нет получателей'
  const locked =
    tg.savingNotify || tg.testingNotify || tg.testingNotifyEvent !== null
  const disabled = locked || !!tg.linkedUsersError || dirty
  const events = tg.adminNotify?.events ?? []
  const count = events.filter((e) => tg.eventToggles[e.key]).length
  const [dialog, open] = useState<{ event: string; title: string } | null>(null)
  return (
    <>
      {dialog && (
        <TelegramPreview
          view={
            dialog.event === 'history'
              ? { mode: 'history' }
              : { ...dialog, mode: 'preview', to: names.join(', '), bot: tg.settings?.bot_username }
          }
          close={() => open(null)}
        />
      )}
      <form
        className="nt-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (dirty && !locked) void tg.handleSaveAdminNotify(e)
        }}
      >
        <div className="nt-layout">
          <div className="nt-side">
            <section className="nt-delivery">
              <header>
                <h3>
                  <Send />
                  Доставка
                </h3>
              </header>
              <div className="nt-channels">
                <label htmlFor="notifyEnabled">
                  <span>
                    Уведомления
                    <small data-warn={tg.notifyEnabled && !names.length}>
                      {tg.linkedUsersError
                        ? 'Проверьте получателей'
                        : tg.recipientsAll && names.length
                          ? 'Все администраторы · ' + names.length
                          : summary(names)}
                    </small>
                  </span>
                  <Switch
                    id="notifyEnabled"
                    checked={tg.notifyEnabled}
                    onCheckedChange={tg.setNotifyEnabled}
                  />
                </label>
                <label htmlFor="notifyOnBackup">
                  <span>
                    Резервные копии
                    <small data-warn={tg.notifyOnBackup && !archives.length}>{summary(archives)}</small>
                  </span>
                  <Switch
                    id="notifyOnBackup"
                    checked={tg.notifyOnBackup}
                    onCheckedChange={tg.setNotifyOnBackup}
                  />
                </label>
              </div>
              {stale && <p role="alert">У части получателей отвязан Telegram.</p>}
              <div className="nt-buttons">
                <Button
                  size="sm"
                  type="button"
                  variant="outline"
                  onClick={() => edit(true)}
                  disabled={locked}
                >
                  <Users />
                  Получатели
                </Button>
                <Button
                  size="sm"
                  type="button"
                  variant="outline"
                  disabled={disabled}
                  onClick={() => open({ event: 'test', title: 'Тестовое сообщение' })}
                >
                  <Send />
                  Проверить — отправить тест
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => open({ event: 'history', title: '' })}
                >
                  <History />
                  История доставки
                </Button>
              </div>
            </section>
            <section className="nt-reports">
              <header>
                <h3>
                  <BarChart3 />
                  Посмотреть пример сводки
                </h3>
                <Link to="/settings/personal">Расписание ↗</Link>
              </header>
              <div>
                {(
                  [
                    ['daily', 'Ежедневная сводка'],
                    ['weekly', 'Еженедельная сводка'],
                    ['image', 'Недельный отчёт в картинке'],
                  ] as const
                ).map(([key, title]) => (
                  <button
                    type="button"
                    key={key}
                    disabled={disabled}
                    onClick={() => open({ event: key, title })}
                  >
                    {key === 'image' && <ImageIcon size={15} />}
                    {title}
                    <ChevronRight size={15} />
                  </button>
                ))}
              </div>
            </section>
          </div>
          <section className="nt-events">
            <header>
              <h3>
                <Bell />
                События
              </h3>
              <span>
                {count} из {events.length}
              </span>
            </header>
            {!tg.notifyEnabled && (
              <p role="status">Доставка уведомлений выключена. Выбор событий сохранится.</p>
            )}
            {children}
          </section>
        </div>
        {dirty && (
          <div className="ba-save">
            <small>Сохраните изменения перед тестовой отправкой.</small>
            <Button type="button" variant="outline" disabled={locked} onClick={tg.resetDelivery}>
              Отменить
            </Button>
            <Button type="submit" disabled={locked}>
              {tg.savingNotify ? 'Сохранение…' : 'Сохранить настройки'}
            </Button>
          </div>
        )}
      </form>
      {editing && <Recipients tg={tg} close={() => edit(false)} />}
    </>
  )
}
