import '@/styles/relay-support.css'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Activity,
  BookOpen,
  Check,
  ChevronRight,
  Copy,
  ExternalLink,
  FileText,
  Heart,
  MessageSquare,
  Send,
  ShieldCheck,
  Star,
  User,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog'
import {
  AUTHOR_CONTACT_URL,
  DONATE_URL,
  FEEDBACK_URL,
  PRIVATE_GROUP_URL,
  REPO_URL,
  DOCS,
} from '@/lib/docsUrls'
import { copyText } from '@/lib/clipboard'
import { useFeatureModules } from '@/context/FeatureModulesContext'

const board = {
  name: 'Доска обратной связи',
  address: FEEDBACK_URL,
  detail: 'На Fider можно найти похожую тему, проголосовать или создать новую запись.',
}
const guides = {
  name: 'Руководства',
  address: DOCS.index,
  detail: 'Инструкции по установке и настройке AdminPanelAZ.',
  icon: BookOpen,
}
const channels = [
  {
    name: 'Группа в Telegram',
    detail: 'Закрытое сообщество проекта',
    icon: Send,
    address: PRIVATE_GROUP_URL,
  },
  { name: 'Написать автору', detail: 'Личные сообщения в Telegram', icon: User, address: AUTHOR_CONTACT_URL },
  {
    name: 'Поддержать проект',
    detail: 'Добровольный донат через CloudTips',
    icon: Heart,
    address: DONATE_URL,
  },
  { name: 'Проект на GitHub', detail: 'Изучить код или поставить звезду', icon: Star, address: REPO_URL },
]
const templates = [
  ['Что произошло', 'Как повторить ошибку', 'Что ожидалось', 'Что получилось', 'Версия панели и браузер'],
  [
    'Какую задачу нужно решить',
    'Как я решаю её сейчас',
    'Что предлагаю изменить',
    'Как это поможет администратору',
  ],
]
export default function SupportTab() {
  const { isSettingsTabEnabled } = useFeatureModules()
  const [kind, pick] = useState(0),
    [target, open] = useState<typeof board>()
  const [result, notify] = useState('')
  function select(item?: typeof board) {
    notify('')
    open(item)
  }
  async function copy(value: string) {
    try {
      if (await copyText(value)) {
        notify('ok')
        return
      }
    } catch {
      notify('error')
      return
    }
    notify('error')
  }
  const text =
    (kind ? 'Идея' : 'Ошибка') +
    ' · AdminPanelAZ\n\n' +
    templates[kind].map((line) => line + '\n…').join('\n\n')
  const row = (item: typeof guides) => (
    <button className="sp-row" key={item.address} onClick={() => select(item)}>
      <item.icon aria-hidden="true" />
      <span>
        <b>{item.name}</b>
        <small>{item.detail}</small>
      </span>
      <ExternalLink />
    </button>
  )
  const feedback =
    result === 'error' ? <small role="alert">Выделите текст и скопируйте вручную.</small> : null
  return (
    <div className="sp">
      <div className="sp-grid">
        <section>
          <h2>
            <MessageSquare />
            Обратная связь
          </h2>
          <p>
            Нашли ошибку или хотите предложить идею? Проверьте доску Fider. Если похожая тема уже есть,
            проголосуйте за неё.
          </p>
          <div className="st-line">
            <Button onClick={() => select(board)}>
              Доска Fider <ExternalLink />
            </Button>
            <small>Аккаунт GitHub не нужен</small>
          </div>
          <div className="st-divider st-line">
            <h2>
              <FileText />
              Шаблон сообщения
            </h2>
            <div className="st-picks" role="group" aria-label="Тип сообщения">
              {['Ошибка', 'Идея'].map((name, i) => (
                <button
                  key={i}
                  aria-pressed={kind === i}
                  onClick={() => {
                    pick(i)
                    notify('')
                  }}
                >
                  {name}
                </button>
              ))}
            </div>
          </div>
          <ol>
            {templates[kind].map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
          <Button variant="outline" className="sp-copy" onClick={() => copy(text)}>
            {!target && result === 'ok' ? (
              <>
                <Check />
                Шаблон скопирован
              </>
            ) : (
              <>
                <Copy />
                Скопировать шаблон
              </>
            )}
          </Button>
          {!target && feedback}
          <small className="sp-safe">
            <ShieldCheck />
            Перед публикацией уберите пароли, токены, адреса серверов и данные абонентов.
          </small>
        </section>
        <aside>
          <section>
            <h2>
              <BookOpen />
              Справка
            </h2>
            {isSettingsTabEnabled('tests') && (
              <Link className="sp-row" to="/settings/tests">
                <Activity />
                <span>
                  <b>Диагностика</b>
                  <small>Проверить панель и найти причину сбоя</small>
                </span>
                <ChevronRight />
              </Link>
            )}
            {row(guides)}
          </section>
          <section>
            <h2>
              <Heart />
              Контакты и поддержка
            </h2>
            {channels.map(row)}
          </section>
        </aside>
      </div>
      <Dialog
        open={!!target}
        onOpenChange={(v) => {
          if (!v) select()
        }}
      >
        {target && (
          <DialogContent className="st-dialog sp-dialog">
            <DialogHeader>
              <DialogTitle>{target.name}</DialogTitle>
              <DialogDescription>{target.detail}</DialogDescription>
            </DialogHeader>
            <label>
              Внешняя ссылка
              <textarea
                rows={target.address.length > 50 ? 4 : target.address.length > 30 ? 3 : 2}
                readOnly
                onFocus={(e) => e.target.select()}
                value={target.address}
              />
            </label>

            {feedback}
            <DialogFooter>
              <Button asChild variant="outline">
                <a href={target.address} target="_blank" rel="noopener noreferrer">
                  Открыть <ExternalLink size={16} />
                </a>
              </Button>
              <Button onClick={() => copy(target.address)}>
                {result === 'ok' ? (
                  <>
                    <Check />
                    Скопировано
                  </>
                ) : (
                  <>
                    <Copy />
                    Скопировать ссылку
                  </>
                )}
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </div>
  )
}
