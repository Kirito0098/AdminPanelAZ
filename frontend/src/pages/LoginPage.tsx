import { FormEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'
import { LogIn, Send, Shield } from 'lucide-react'
import {
  ApiError,
  getCaptchaRequired,
  getPasskeyLoginOptions,
  getTelegramLoginConfig,
  login2FA,
  loginWithCaptcha,
  verifyPasskeyLogin,
} from '@/api/client'
import { authenticatePasskey } from '@/lib/passkeys'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import Spinner from '@/components/ui/Spinner'
import ServerUnavailableScreen from '@/components/ServerUnavailableScreen'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { readLoginRedirectParams } from '@/lib/loginRedirectParams'
import { clearWebSessionId, storeWebSessionId } from '@/lib/webSession'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'

import { publicApiUrl } from '@/lib/panelBase'

export default function LoginPage() {
  const { user, login, loading, setToken, unavailable, retry, sessionEnded } = useAuth()
  const { error: notifyError } = useNotifications()
  const [searchParams] = useSearchParams()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [captchaText, setCaptchaText] = useState('')
  const [captchaId, setCaptchaId] = useState('')
  const [captchaImageUrl, setCaptchaImageUrl] = useState('')
  const [captchaRequired, setCaptchaRequired] = useState(false)
  const [tgBot, setTgBot] = useState('')
  const [tgOidcStartUrl, setTgOidcStartUrl] = useState('')
  const [tgLegacyEnabled, setTgLegacyEnabled] = useState(false)
  const [tgLoginReason, setTgLoginReason] = useState<string | null>(null)
  const [telegramModuleEnabled, setTelegramModuleEnabled] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [needs2FA, setNeeds2FA] = useState(false)
  const [passkeyAvailable, setPasskeyAvailable] = useState(false)
  const [totpAvailable, setTotpAvailable] = useState(true)
  const [tempToken, setTempToken] = useState('')
  const [totpCode, setTotpCode] = useState('')
  const telegramLoginRef = useRef<HTMLDivElement>(null)
  const telegramAuthCallback = useMemo(
    () => (typeof window !== 'undefined' ? publicApiUrl('/auth/telegram') : ''),
    [],
  )

  useEffect(() => {
    const { token, webSessionId, tgError } = readLoginRedirectParams(window.location.hash, searchParams)
    if (token && setToken) {
      if (webSessionId) storeWebSessionId(webSessionId)
      else clearWebSessionId()
      setToken(token)
      if (window.location.hash) {
        window.history.replaceState(null, '', window.location.pathname + window.location.search)
      }
    }
    if (tgError) {
      notifyError(tgError)
      const next = new URLSearchParams(searchParams)
      next.delete('tg_error')
      const qs = next.toString()
      window.history.replaceState(null, '', `${window.location.pathname}${qs ? `?${qs}` : ''}`)
    }
  }, [searchParams, setToken, notifyError])

  const refreshCaptcha = async () => {
    try {
      const resp = await fetch(publicApiUrl('/auth/captcha'))
      const id = resp.headers.get('X-Captcha-Id') || ''
      const contentType = resp.headers.get('content-type') || ''
      if (!resp.ok || !contentType.startsWith('image/') || !id) {
        throw new ApiError('Не удалось получить капчу', resp.status)
      }
      const blob = await resp.blob()
      setCaptchaId(id)
      setCaptchaImageUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return URL.createObjectURL(blob)
      })
      setCaptchaText('')
      setCaptchaRequired(true)
    } catch {
      notifyError('Не удалось получить капчу — проверьте связь с панелью и нажмите «Обновить капчу»')
    }
  }

  useEffect(() => {
    getCaptchaRequired()
      .then((d) => {
        setCaptchaRequired(d.required)
        if (d.required) return refreshCaptcha()
      })
      .catch(() => {})
    getTelegramLoginConfig()
      .catch(() => null)
      .then((tgConfig) => {
        if (!tgConfig) {
          setTgLoginReason('Не удалось загрузить настройки Telegram')
          return
        }
        if (tgConfig.module_enabled === false) {
          setTelegramModuleEnabled(false)
          setTgLoginReason('Модуль Telegram отключён в настройках модулей')
          return
        }
        setTgOidcStartUrl('')
        setTgLegacyEnabled(false)
        setTgBot('')

        const method = tgConfig.auth_method === 'oidc' ? 'oidc' : tgConfig.auth_method === 'legacy' ? 'legacy' : null

        if (method === 'oidc') {
          setTgOidcStartUrl(tgConfig.oidc_start_url || '')
        } else if (method === 'legacy') {
          const legacyReady = Boolean(tgConfig.legacy_enabled && tgConfig.bot_username)
          setTgLegacyEnabled(legacyReady)
          if (legacyReady) {
            setTgBot(tgConfig.bot_username)
          }
        }

        if (tgConfig.enabled) {
          setTgLoginReason(null)
          return
        }
        if (method === 'oidc' && tgConfig.auth_method === 'oidc' && !tgConfig.oidc_start_url) {
          setTgLoginReason('OpenID Connect выбран, но Client ID/Secret не заполнены')
          return
        }
        if (method === 'legacy' && !tgConfig.bot_username) {
          setTgLoginReason('Укажите токен и username бота на вкладке «Бот и авторизация»')
          return
        }
        if (!method) {
          setTgLoginReason('Настройте вход в разделе «Telegram → Бот и авторизация»')
          return
        }
        setTgLoginReason('Завершите настройку выбранного способа входа')
      })
  }, [])

  useEffect(() => {
    const container = telegramLoginRef.current
    if (!container || !tgBot || !tgLegacyEnabled || !telegramAuthCallback) {
      if (container) container.innerHTML = ''
      return
    }
    container.innerHTML = ''
    const script = document.createElement('script')
    script.async = true
    script.src = 'https://telegram.org/js/telegram-widget.js?22'
    script.setAttribute('data-telegram-login', tgBot)
    script.setAttribute('data-size', 'large')
    script.setAttribute('data-auth-url', telegramAuthCallback)
    script.setAttribute('data-request-access', 'write')
    container.appendChild(script)
  }, [tgBot, tgLegacyEnabled, telegramAuthCallback])

  useEffect(() => {
    return () => {
      if (captchaImageUrl) URL.revokeObjectURL(captchaImageUrl)
    }
  }, [captchaImageUrl])

  if (loading) {
    return (
      <div className="flex min-h-dscreen items-center justify-center bg-background">
        <Spinner label="Загрузка..." />
      </div>
    )
  }

  if (user) return <Navigate to="/" replace />
  if (unavailable) return <ServerUnavailableScreen message={unavailable} onRetry={() => void retry()} />

  const resetTwoFactorStep = () => {
    setNeeds2FA(false)
    setTempToken('')
    setTotpCode('')
    setPasskeyAvailable(false)
    setTotpAvailable(true)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setSubmitting(true)
    try {
      if (needs2FA && tempToken) {
        if (!totpAvailable) return
        const res = await login2FA(tempToken, totpCode)
        if (setToken) await setToken(res.access_token)
        return
      }
      if (captchaRequired && !captchaId) {
        notifyError('Капча не загружена — нажмите «Обновить капчу», чтобы получить новую')
        return
      }
      let res: Awaited<ReturnType<typeof login>>
      let sessionApplied = false
      if (captchaRequired && captchaId) {
        res = await loginWithCaptcha(username, password, captchaId, captchaText)
      } else {
        res = await login(username, password)
        sessionApplied = true
      }
      if ('requires_2fa' in res && res.requires_2fa) {
        setNeeds2FA(true)
        setTempToken(res.temp_token)
        setPasskeyAvailable(Boolean(res.passkey_available))
        setTotpAvailable(res.totp_available !== false)
        return
      }
      if (!sessionApplied && 'access_token' in res && res.access_token && setToken) {
        await setToken(res.access_token)
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Ошибка входа'
      if (needs2FA && err instanceof ApiError && err.status === 401 && msg.includes('истекла')) resetTwoFactorStep()
      const needsCaptcha =
        err instanceof ApiError &&
        (err.status === 400 || msg.toLowerCase().includes('капч'))
      try {
        notifyError(msg)
      } catch {
        console.error('Login failed:', msg)
      }
      if (needsCaptcha) {
        setCaptchaRequired(true)
        await refreshCaptcha()
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handlePasskeyLogin = async () => {
    if (!tempToken) return
    setSubmitting(true)
    try {
      const { options } = await getPasskeyLoginOptions(tempToken)
      const { sessionKey, credential } = await authenticatePasskey(options)
      const res = await verifyPasskeyLogin(tempToken, sessionKey, credential)
      if (setToken) await setToken(res.access_token)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401 && err.message.includes('истекла')) resetTwoFactorStep()
      notifyError(err instanceof Error ? err.message : 'Passkey вход не выполнен')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-dscreen min-w-0 items-center justify-center overflow-x-hidden bg-gradient-to-br from-background via-background to-primary/5 p-4">
      <Card className="w-full min-w-0 max-w-md shadow-lg">
        <CardHeader className="text-center">
          <div className="mx-auto mb-2 flex h-14 w-14 items-center justify-center rounded-xl bg-primary text-primary-foreground">
            <Shield size={28} />
          </div>
          <CardTitle className="text-2xl">Панель администратора</CardTitle>
          <CardDescription>Вход в панель</CardDescription>
        </CardHeader>
        <CardContent className="min-w-0">
          {sessionEnded && (
            <SettingsAlert variant="info" className="mb-4">
              Сессия завершена: срок входа истёк или сессию отозвали. Войдите снова.
            </SettingsAlert>
          )}
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="username">Логин</Label>
              <Input
                id="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
                placeholder="admin"
                required={!needs2FA}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="password">Пароль</Label>
              <Input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                placeholder="••••••••"
                required={!needs2FA}
              />
            </div>
            {needs2FA && (
              <div className="space-y-3 rounded-lg border bg-muted/30 p-3 sm:p-4">
                {totpAvailable ? (
                  <div className="space-y-2">
                    <Label htmlFor="totp" className="text-sm">
                      Код 2FA
                    </Label>
                    <Input
                      id="totp"
                      value={totpCode}
                      onChange={(e) => setTotpCode(e.target.value.replace(/\s/g, ''))}
                      placeholder="123456"
                      autoComplete="one-time-code"
                    />
                  </div>
                ) : (
                  !passkeyAvailable && (
                    <p className="text-sm text-muted-foreground">
                      Для этого аккаунта не настроен ни TOTP, ни passkey. Включите 2FA или зарегистрируйте passkey в
                      профиле.
                    </p>
                  )
                )}
                {passkeyAvailable && (
                  <div className="space-y-2 border-t pt-3">
                    <p className="text-sm text-muted-foreground">Или войдите с passkey на этом устройстве</p>
                    <Button
                      type="button"
                      variant="outline"
                      className="w-full"
                      disabled={submitting}
                      onClick={() => void handlePasskeyLogin()}
                    >
                      Войти с passkey
                    </Button>
                  </div>
                )}
              </div>
            )}
            {captchaRequired && !needs2FA && (
              <div className="space-y-2">
                <Label htmlFor="captcha" className="text-sm">
                  Капча
                </Label>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <img
                    src={captchaImageUrl || undefined}
                    alt="Капча"
                    className="h-12 max-w-full rounded border object-contain"
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="w-full shrink-0 sm:w-auto"
                    onClick={() => void refreshCaptcha()}
                    title="Обновить капчу"
                    aria-label="Обновить капчу"
                  >
                    ↻
                  </Button>
                </div>
                <Input
                  id="captcha"
                  value={captchaText}
                  onChange={(e) => setCaptchaText(e.target.value.toUpperCase())}
                  placeholder="Код с картинки"
                  required
                />
              </div>
            )}
            {(!needs2FA || totpAvailable) && (
              <Button type="submit" className="w-full" disabled={submitting}>
                {submitting ? (
                  'Вход...'
                ) : (
                  <>
                    <LogIn size={16} />
                    Войти
                  </>
                )}
              </Button>
            )}
            {telegramModuleEnabled && !tgOidcStartUrl && !tgBot && tgLoginReason && (
              <p className="rounded-md border border-dashed px-3 py-2 text-center text-xs text-muted-foreground">
                {tgLoginReason}
              </p>
            )}
          </form>
          {(tgOidcStartUrl || tgLegacyEnabled) && (
            <div className="space-y-3 border-t pt-4">
              {tgOidcStartUrl && (
                <Button type="button" variant="secondary" className="w-full" asChild>
                  <a href={tgOidcStartUrl}>
                    <Send size={16} />
                    Войти через Telegram
                  </a>
                </Button>
              )}
              {tgLegacyEnabled && (
                <div className="max-w-full overflow-hidden">
                  <div ref={telegramLoginRef} className="flex min-h-[44px] max-w-full justify-center overflow-hidden" />
                </div>
              )}
              {telegramModuleEnabled && tgLoginReason && (tgOidcStartUrl || tgBot) && (
                <p className="text-center text-xs text-muted-foreground">{tgLoginReason}</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
