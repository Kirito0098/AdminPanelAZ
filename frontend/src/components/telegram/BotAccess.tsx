import type { TelegramSettingsHook } from './useTelegramSettings'
import type { ComponentType, FormEvent } from 'react'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useState, useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { Bot, LogIn, Check, ChevronDown, ArrowUpRight, Copy, Send } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import TelegramBotAuthGuide from '@/components/telegram/TelegramBotAuthGuide'

function SecretField({
  id,
  label,
  saved,
  value,
  change,
  disabled,
}: {
  id: string
  label: string
  saved: boolean
  value: string
  change: (v: string) => void
  disabled: boolean
}) {
  const [edit, open] = useState(false)
  const saving = useRef(false)
  useEffect(() => {
    if (saving.current && !disabled && !value) open(false)
    saving.current = disabled
  }, [disabled, value])
  return (
    <div className="ba-field">
      <span>{label}</span>
      {saved && !edit && !value ? (
        <button
          type="button"
          className="ba-secret"
          aria-label={'Заменить ' + label.toLowerCase()}
          onClick={() => open(true)}
        >
          <span>
            <Check size={15} />
            Сохранён
          </span>
          <b>Заменить</b>
        </button>
      ) : (
        <div className="ba-edit">
          <Input
            id={id}
            type="password"
            aria-label={label}
            autoFocus={saved}
            autoComplete="new-password"
            value={value}
            onChange={(e) => change(e.target.value)}
            placeholder={saved ? 'Новое значение' : 'Из BotFather'}
          />
          {saved && (
            <button
              type="button"
              onClick={() => {
                change('')
                open(false)
              }}
            >
              Отмена
            </button>
          )}
        </div>
      )}
    </div>
  )
}

export default function BotAccess({
  tg,
  domain,
  copyDomain,
  CopyField,
  submit,
}: {
  tg: TelegramSettingsHook
  domain: string
  copyDomain: () => void
  CopyField: ComponentType<{ id: string; label: string; value: string; hint: string }>
  submit: (event: FormEvent<HTMLFormElement>) => void
}) {
  const { confirm, dialogProps } = useConfirmDialog()
  const s = tg.settings
  const [reset, setReset] = useState(0)
  if (!s) return null
  const dirty = tg.dirty.bot
  const methods = [
    ['legacy', 'Виджет'],
    ['oidc', 'OpenID Connect'],
    ['none', 'Выключен'],
  ] as const
  const discard = () => {
    tg.setBotToken('')
    tg.setOidcClientSecret('')
    tg.setBotUsername(s.bot_username || '')
    tg.setOidcClientId(s.oidc_client_id || '')
    tg.setAuthMethod(s.auth_method === 'oidc' || s.auth_method === 'none' ? s.auth_method : 'legacy')
    tg.setAuthMaxAge(String(s.auth_max_age_seconds || 300))
    setReset((x) => x + 1)
  }
  return (
    <div className="ba">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <form
        onSubmit={(e) => {
          if (!dirty || tg.saving) e.preventDefault()
          else submit(e)
        }}
      >
        <fieldset className="ba-grid" key={reset} disabled={tg.saving}>
          <section>
            <h3>
              <Bot />
              Данные бота
            </h3>
            <div className="ba-fields">
              <label className="ba-field" htmlFor="botUsername">
                Имя бота
                <div className="ba-name">
                  <span>@</span>
                  <Input
                    id="botUsername"
                    value={tg.botUsername}
                    placeholder="mybot"
                    required
                    pattern="[A-Za-z0-9_]+"
                    title="Латинские буквы, цифры и подчёркивание"
                    onChange={(e) => tg.setBotUsername(e.target.value.replace(/^@/, ''))}
                  />
                </div>
              </label>
              <SecretField
                id="botToken"
                label="Токен бота"
                saved={s.bot_token_set}
                value={tg.botToken}
                change={tg.setBotToken}
                disabled={tg.saving}
              />
            </div>
            <footer>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={tg.testing || !s.bot_token_set || dirty || tg.dirty.notify}
                onClick={() =>
                  confirm({
                    title: 'Отправить тестовое сообщение?',
                    description: 'Сообщение получат сохранённые получатели резервных копий.',
                    confirmLabel: 'Отправить',
                    onConfirm: tg.handleTest,
                  })
                }
              >
                <Send size={14} />
                {tg.testing ? 'Проверка…' : 'Тестовое сообщение'}
              </Button>
            </footer>
          </section>
          <section>
            <h3>
              <LogIn />
              Вход через Telegram
            </h3>
            <div className="ba-fields">
              <div className="ba-field">
                <span id="ba-method">Способ входа</span>
                <div role="radiogroup" aria-labelledby="ba-method" className="ba-modes">
                  {methods.map(([key, title]) => (
                    <label key={key} data-active={tg.authMethod === key}>
                      <input
                        type="radio"
                        name="telegram-login"
                        value={key}
                        data-auth-method={key}
                        checked={tg.authMethod === key}
                        onChange={() => tg.setAuthMethod(key)}
                      />
                      {title}
                    </label>
                  ))}
                </div>
              </div>
              {tg.authMethod === 'oidc' ? (
                <>
                  <div className="ba-pair">
                    <label className="ba-field" htmlFor="oidcClientId">
                      ID клиента
                      <Input
                        id="oidcClientId"
                        pattern="[0-9]+"
                        title="Числовой ID из BotFather"
                        inputMode="numeric"
                        placeholder="Из BotFather"
                        value={tg.oidcClientId}
                        onChange={(e) => tg.setOidcClientId(e.target.value)}
                      />
                    </label>
                    <SecretField
                      id="oidcClientSecret"
                      label="Секрет клиента"
                      saved={s.oidc_client_secret_set}
                      value={tg.oidcClientSecret}
                      change={tg.setOidcClientSecret}
                      disabled={tg.saving}
                    />
                  </div>
                  {!s.oidc_trusted_origin?.startsWith('https://') && (
                    <p role="alert">Для входа нужен адрес панели с HTTPS.</p>
                  )}
                  <details open={!s.oidc_client_secret_set || !s.oidc_client_id}>
                    <summary>
                      Адреса для BotFather
                      <ChevronDown size={16} />
                    </summary>
                    <p>Откройте Bot Settings → Web Login в BotFather. Скопируйте оба адреса без изменений.</p>
                    <CopyField
                      id="oidcRedirectUri"
                      label="Адрес возврата · Redirect URI"
                      value={s.oidc_callback_url || ''}
                      hint="Сюда Telegram вернёт пользователя после входа."
                    />
                    <CopyField
                      id="oidcTrustedOrigin"
                      label="Доверенный адрес · Trusted Origins"
                      value={s.oidc_trusted_origin || ''}
                      hint="Только протокол и домен."
                    />
                  </details>
                </>
              ) : tg.authMethod === 'legacy' ? (
                <>
                  <div className="ba-pair">
                    <div className="ba-field">
                      <span>Домен панели</span>
                      <Button
                        type="button"
                        className="ba-domain"
                        variant="outline"
                        onClick={copyDomain}
                        aria-label={'Скопировать домен ' + domain}
                        title={domain}
                      >
                        <span>{domain}</span>
                        <Copy size={15} />
                      </Button>
                    </div>
                    <label className="ba-field" htmlFor="authMaxAge">
                      Срок действия входа, сек.
                      <Input
                        id="authMaxAge"
                        type="number"
                        min={30}
                        max={86400}
                        value={tg.authMaxAge}
                        onChange={(e) => tg.setAuthMaxAge(e.target.value)}
                      />
                    </label>
                  </div>
                  <p>Отправьте /setdomain в BotFather и укажите домен панели.</p>
                </>
              ) : (
                <p>
                  Для входа в панель останутся логин и пароль. Бот продолжит принимать команды и отправлять
                  уведомления, если они включены.
                </p>
              )}
            </div>
            {tg.loginConfigured && (
              <footer>
                <Link to="/login" target="_blank" rel="noreferrer">
                  {dirty ? 'Открыть вход с сохранёнными настройками' : 'Открыть страницу входа'}
                  <ArrowUpRight size={15} />
                </Link>
              </footer>
            )}
          </section>
        </fieldset>
        {dirty && (
          <div className="ba-save">
            <small>Есть несохранённые изменения</small>
            <Button type="button" variant="outline" disabled={tg.saving} onClick={discard}>
              Отменить
            </Button>
            <Button type="submit" disabled={tg.saving}>
              {tg.saving ? 'Сохранение…' : 'Сохранить'}
            </Button>
          </div>
        )}
      </form>
      <TelegramBotAuthGuide
        panelDomain={domain}
        authMethod={tg.authMethod}
        loginConfigured={tg.loginConfigured}
        legacyLoginReady={tg.legacyLoginReady}
        oidcLoginReady={tg.oidcLoginReady}
        botTokenSet={s.bot_token_set}
        botUsername={tg.botUsername}
        oidcCallbackUrl={s.oidc_callback_url}
        oidcTrustedOrigin={s.oidc_trusted_origin}
      />
    </div>
  )
}
