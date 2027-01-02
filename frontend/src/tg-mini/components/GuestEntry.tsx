import { useEffect, useState } from 'react'
import { ArrowUpRight, ChevronDown, ClipboardList, Link2, RefreshCw, Send } from 'lucide-react'
import PanelBrand from '@/components/PanelBrand'
import { Button } from '@/components/ui/button'
import { getTgMiniPublicConfig } from '@/tg-mini/api'
import type { LoginIssue } from '@/tg-mini/context/TgAuthContext'
import { openExternalLink } from '@/tg-mini/lib/shareDownloadLink'
import '../styles/guest.css'

type Issue = LoginIssue | 'outside'

const messages = {
  outside: ['Откройте приложение в Telegram', 'Перейдите в чат с ботом и запустите приложение из меню.'],
  unlinked: ['Добро пожаловать!', 'Этот аккаунт Telegram пока не привязан. Выберите, с чего начать.'],
  expired: ['Срок входа истёк', 'Закройте это окно и заново откройте приложение через меню бота.'],
  invalid: ['Не удалось подтвердить вход', 'Запустите приложение заново из чата с ботом.'],
  disabled: ['Аккаунт отключён', 'Обратитесь к администратору, чтобы восстановить доступ.'],
  offline: ['Нет связи с сервером', 'Проверьте подключение к интернету и повторите вход.'],
  limited: ['Слишком много попыток', 'Подождите несколько минут и повторите вход.'],
  temporary: ['Вход временно недоступен', 'Попробуйте ещё раз через минуту.'],
} satisfies Record<Issue, [string, string]>

export default function GuestEntry({ issue, retry }: { issue: Issue; retry: () => Promise<void> }) {
  const guest = issue === 'unlinked'
  const needsBot = guest || issue === 'outside' || issue === 'expired' || issue === 'invalid'
  const [accepting, setAccepting] = useState<boolean>()
  const [bot, setBot] = useState<string | null>()
  useEffect(() => {
    if (!needsBot) return
    let alive = true
    void getTgMiniPublicConfig()
      .then(({ bot_configured, bot_username, accept_access_requests }) => {
        if (!alive) return
        setAccepting(accept_access_requests)
        setBot(bot_configured && bot_username && /^[a-zA-Z0-9_]{5,32}$/.test(bot_username)
          ? 'https://t.me/' + bot_username : null)
      })
      .catch(() => { if (alive) setBot(null) })
    return () => { alive = false }
  }, [needsBot])

  const [title, description] = messages[issue]
  return (
    <main className="tg-guest">
      <PanelBrand label="AdminPanelAZ" />
      <section className="tg-guest-card" aria-labelledby="tg-entry-title">
        <h1 id="tg-entry-title">{title}</h1>
        <p className="tg-mini-muted">{description}</p>
        {guest && bot ? (
          <>
            {accepting === false && <p role="status" className="tg-mini-muted">Приём новых заявок закрыт.</p>}
            {accepting && (
              <Button onClick={() => openExternalLink(bot + '?start=guest_access')}>
                <Send size={17} /> Запросить доступ <ArrowUpRight size={16} />
              </Button>
            )}
            <Button variant={accepting ? 'outline' : 'default'} onClick={() => openExternalLink(bot + '?start=guest_link')}>
              <Link2 size={17} /> Привязать аккаунт
            </Button>
            <Button variant="outline" onClick={() => openExternalLink(bot + '?start=guest_status')}>
              <ClipboardList size={17} /> Статус и отмена заявки
            </Button>
          </>
        ) : needsBot && bot ? (
          <Button onClick={() => openExternalLink(bot)}>Открыть бота <ArrowUpRight size={16} /></Button>
        ) : null}
        {needsBot && bot === null && (
          <p role="status" className="tg-mini-muted">Ссылка недоступна. Откройте чат с ботом и отправьте /start.</p>
        )}
        {guest && (
          <details open={bot === null}>
            <summary>Как подключиться <ChevronDown size={16} /></summary>
            {accepting && <p>Запросите доступ в боте и дождитесь решения администратора.</p>}
            <p>Если уже подали заявку, в боте можно проверить её статус или отменить до одобрения.</p>
            <p>Если аккаунт уже есть, получите код в панели в разделе «Мой профиль → Telegram». Отправьте боту команду <code>/link</code> и код через пробел.</p>
            <p>После привязки вернитесь сюда и повторите вход.</p>
          </details>
        )}
      </section>
      {issue !== 'outside' && issue !== 'expired' && issue !== 'invalid' && (
        <Button variant={guest ? 'ghost' : 'default'} onClick={() => void retry()}>
          <RefreshCw size={16} /> Повторить вход
        </Button>
      )}
    </main>
  )
}
