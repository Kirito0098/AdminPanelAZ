import { useEffect, useState } from 'react'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Send, CheckCircle2, AlertCircle, MinusCircle, History, RefreshCw } from 'lucide-react'
import { Link } from 'react-router-dom'
import { telegramDiagnostics, telegramPreview, telegramTestSelf } from '@/api/client'
import DeliveryHistory from '@/components/notifications/DeliveryHistory'

type View =
  | { mode: 'history' }
  | { mode: 'diagnostics' }
  | { mode: 'preview'; event: string; title: string; to: string; bot?: string }
function useLoad<T>(load: () => Promise<T>) {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState('')
  const [run, setRun] = useState(0)
  useEffect(() => {
    let active = true
    setError('')
    setValue(undefined)
    void (async () => {
      try {
        const result = await load()
        if (active) setValue(result)
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : 'Не удалось получить данные')
      }
    })()
    return () => {
      active = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one request per dialog mount or explicit retry
  }, [run])
  return { value, retry: () => setRun((x) => x + 1), error }
}
function DeliveryLog() {
  return (
    <>
      <DialogTitle>История доставки</DialogTitle>
      <DialogDescription>Уведомления Telegram и личные тесты.</DialogDescription>
      <DeliveryHistory telegram />
    </>
  )
}
function Diagnostics() {
  const {
    value: s,
    error,
    retry,
  } = useLoad(async () => ({
    ...(await telegramDiagnostics()),
    stamp: new Date().toLocaleTimeString('ru-RU'),
  }))
  const relay = !!s?.checks.length
  const items: [string, string, boolean | null][] = s
    ? [
        ['Токен бота', s.configured ? 'Указан' : 'Добавьте токен', s.configured],
        [
          'Telegram API',
          !s.configured ? 'Без проверки' : s.available ? (relay ? 'Через узел' : 'Напрямую') : 'Нет связи',
          s.available ?? null,
        ],
        [
          'Webhook',
          relay
            ? 'Не нужен при опросе'
            : !s.interactive
              ? 'Команды выключены'
              : s.webhook == null
                ? 'Без проверки'
                : s.webhook
                  ? 'Подключён'
                  : 'Нужно подключить',
          s.webhook ?? null,
        ],
        ...s.checks.map((c, i): [string, string, boolean] => [
          (i ? 'Резерв ' + i : 'Основной') + ' · ' + c.name,
          c.ok ? 'Доступен' : 'Нет ответа',
          c.ok,
        ]),
      ]
    : []
  return (
    <>
      <DialogTitle>Диагностика бота</DialogTitle>
      <DialogDescription>
        Проверяем сохранённые настройки и доступ к Telegram без отправки сообщений.
      </DialogDescription>
      <div className="tg-results" aria-live="polite">
        {!s ? (
          <p>{error || 'Проверяем настройки…'}</p>
        ) : (
          items.map(([name, value, ok]) => {
            const Icon = ok === null ? MinusCircle : ok ? CheckCircle2 : AlertCircle
            return (
              <div key={name}>
                <b>{name}</b>
                <span data-state={ok === null ? 'skip' : ok ? 'ok' : 'error'}>
                  <Icon size={15} />
                  {value}
                </span>
              </div>
            )
          })
        )}
      </div>
      <div className="tg-actions">
        <small>{s && 'Проверено в ' + s.stamp}</small>
        <Button variant="outline" disabled={!s && !error} onClick={retry}>
          <RefreshCw size={15} />
          Повторить
        </Button>
      </div>
    </>
  )
}
function Example({ draft, history }: { draft: Extract<View, { mode: 'preview' }>; history: () => void }) {
  const { value, error, retry } = useLoad(() => telegramPreview(draft.event))
  const [sending, busy] = useState(false),
    [done, finish] = useState(false),
    [failure, fail] = useState('')
  const test = async () => {
    busy(true)
    fail('')
    try {
      await telegramTestSelf(draft.event)
      finish(true)
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Не удалось отправить тест')
    } finally {
      busy(false)
    }
  }
  return (
    <>
      <DialogTitle>Пример сообщения</DialogTitle>
      <DialogDescription>
        {draft.event === 'image'
          ? 'Пример на вымышленных данных. По кнопке «Тест только мне» вы получите отчёт с данными панели за последние 7 дней.'
          : 'Просмотр без отправки. Тест получит только ваш аккаунт.'}
      </DialogDescription>
      {!value ? (
        <>
          <p>{error || 'Готовим пример…'}</p>
          {error && <Button onClick={retry}>Повторить</Button>}
        </>
      ) : (
        <>
          <section>
            <strong>
              <Send size={16} /> {draft.bot ? '@' + draft.bot.replace(/^@/, '') : 'Telegram'}
            </strong>
            <h3>{draft.title}</h3>
            {value.image ? (
              <img src={'data:image/png;base64,' + value.image} alt={draft.title} />
            ) : (
              <p className="whitespace-pre-wrap">{value.text}</p>
            )}
          </section>
          <p>Обычная рассылка · {draft.to || 'нет получателей'}</p>
          {failure && <p role="alert">{failure}</p>}
          {!value.linked ? (
            <Link to="/settings/personal">Привязать Telegram в профиле ↗</Link>
          ) : (
            <div className="tg-actions">
              <small role="status">
                {done ? 'Telegram принял тест · ' : 'Получатель теста · '}
                {value.username}
              </small>
              {(done || failure) && (
                <Button variant="outline" onClick={history}>
                  <History size={15} />
                  История
                </Button>
              )}
              {!done && (
                <Button disabled={!value.configured || sending} onClick={() => void test()}>
                  {sending ? 'Отправляем…' : 'Тест только мне'}
                </Button>
              )}
            </div>
          )}
        </>
      )}
    </>
  )
}
export default function TelegramPreview({ view, close }: { view: View; close: () => void }) {
  const [history, show] = useState(false)
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
    >
      <DialogContent className="tg-preview">
        {history || view.mode === 'history' ? (
          <DeliveryLog />
        ) : view.mode === 'diagnostics' ? (
          <Diagnostics />
        ) : (
          <Example draft={view} history={() => show(true)} />
        )}
      </DialogContent>
    </Dialog>
  )
}
