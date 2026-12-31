import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'
import { Eye, EyeOff, LogIn, RefreshCw, Send } from 'lucide-react'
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
import PanelBrand from '@/components/PanelBrand'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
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
  const [showPassword, setShowPassword] = useState(false)
  const [password, setPassword] = useState('')
  const [captchaText, setCaptchaText] = useState('')
  const [captchaId, setCaptchaId] = useState('')
  const [captchaImageUrl, setCaptchaImageUrl] = useState('')
  const [captchaRequired, setCaptchaRequired] = useState(false)
  const [tgBot, setTgBot] = useState('')
  const [tgOidcStartUrl, setTgOidcStartUrl] = useState('')
  const [tgLegacyEnabled, setTgLegacyEnabled] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [needs2FA, setNeeds2FA] = useState(false)
  const [passkeyAvailable, setPasskeyAvailable] = useState(false)
  const [totpAvailable, setTotpAvailable] = useState(true)
  const [tempToken, setTempToken] = useState('')
  const [totpCode, setTotpCode] = useState('')
  const [codeError, setCodeError] = useState('')
  const passwordRef = useRef<HTMLInputElement>(null)
  const returnToPassword = useRef(false)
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

  const refreshCaptcha = useCallback(async () => {
    try {
      const resp = await fetch(publicApiUrl('/auth/captcha'))
      const id = resp.headers.get('X-Captcha-Id') || ''
      const contentType = resp.headers.get('content-type') || ''
      if (!resp.ok || !contentType.startsWith('image/') || !id) {
        throw new ApiError('Не удалось получить капчу', resp.status)
      }
      const blob = await resp.blob()
      setCaptchaId(id)
      setCaptchaImageUrl(URL.createObjectURL(blob))
      setCaptchaText('')
      setCaptchaRequired(true)
    } catch {
      notifyError('Не удалось получить капчу — проверьте связь с панелью и нажмите «Обновить капчу»')
    }
  }, [notifyError])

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
        // Почему вход через Telegram не настроен, видно в разделе «Telegram», а не посетителю.
        if (!tgConfig || tgConfig.module_enabled === false) return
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
      })
  }, [refreshCaptcha])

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
  }, [tgBot, tgLegacyEnabled, telegramAuthCallback, needs2FA, loading, unavailable])

  useEffect(() => {
    return () => {
      if (captchaImageUrl) URL.revokeObjectURL(captchaImageUrl)
    }
  }, [captchaImageUrl])

  useEffect(() => {
    if (!needs2FA && returnToPassword.current) {
      passwordRef.current?.focus()
      returnToPassword.current = false
    }
  }, [needs2FA])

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
    if (captchaRequired) {
      setCaptchaId('')
      setCaptchaImageUrl('')
      setCaptchaText('')
      void refreshCaptcha()
    }
    returnToPassword.current = true
    setNeeds2FA(false)
    setTempToken('')
    setTotpCode('')
    setCodeError('')
    setPasskeyAvailable(false)
    setTotpAvailable(true)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (submitting) return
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
        setPassword('')
        setShowPassword(false)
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
      if (needs2FA && err instanceof ApiError && !msg.includes('истекла')) setCodeError(msg)
      else notifyError(msg)
      if (!needs2FA && needsCaptcha) {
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
    <div className="relay-login flex min-h-dscreen items-center justify-center bg-background p-3 sm:p-6">
      <Card className="w-full min-w-0 max-w-[420px] rounded-[18px] shadow-none">
        <CardHeader className="items-start space-y-2 p-4 sm:p-6">
          <div className="mb-3"><PanelBrand /></div>
          <h1 className="text-2xl font-semibold leading-tight tracking-tight sm:text-[28px]">
            {needs2FA ? 'Подтверждение входа' : 'Вход в панель'}
          </h1>
          <CardDescription className="max-w-full break-words">
            {needs2FA ? (
              <>Аккаунт <strong className="text-foreground">{username}</strong></>
            ) : (
              'Используйте данные своей учётной записи'
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="min-w-0 px-4 pb-4 sm:px-6 sm:pb-6">
          {sessionEnded && (
            <SettingsAlert variant="info" className="mb-4">
              Сессия завершена: срок входа истёк или сессию отозвали. Войдите снова.
            </SettingsAlert>
          )}
          <form onSubmit={handleSubmit} className="space-y-4">
            {!needs2FA && (
              <>
                <div className="space-y-2">
                  <Label htmlFor="username">Логин</Label>
                  <Input
                    id="username"
                    autoCapitalize="none"
                    spellCheck={false}
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    autoComplete="username"
                    placeholder="admin"
                    required
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="password">Пароль</Label>
                  <div className="relative">
                    <Input
                      ref={passwordRef}
                      id="password"
                      type={showPassword ? 'text' : 'password'}
                      className="pr-11"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      autoComplete="current-password"
                      placeholder="••••••••"
                      required
                    />
                    <button
                      type="button"
                      className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-lg text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      aria-controls="password"
                      aria-label={showPassword ? 'Скрыть пароль' : 'Показать пароль'}
                      onClick={() => setShowPassword((value) => !value)}
                    >
                      {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                    </button>
                  </div>
                </div>
              </>
            )}
            {needs2FA && (
              <div className="space-y-3 rounded-lg border bg-muted/30 p-3 sm:p-4">
                {totpAvailable ? (
                  <div className="space-y-2">
                    <Label htmlFor="totp" className="text-sm">
                      Код из приложения или резервный
                    </Label>
                    <Input
                      id="totp"
                      value={totpCode}
                      onChange={(e) => {
                        setTotpCode(e.target.value.replace(/\s/g, ''))
                        setCodeError('')
                      }}
                      placeholder="123456"
                      autoComplete="one-time-code"
                      required
                      autoFocus
                      aria-invalid={Boolean(codeError)}
                      aria-describedby={codeError ? 'totp-error' : undefined}
                    />
                    {codeError && (
                      <p id="totp-error" role="alert" className="text-sm text-destructive">
                        {codeError}
                      </p>
                    )}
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
                  <div className={totpAvailable ? 'space-y-2 border-t pt-3' : undefined}>
                    {totpAvailable && <p className="text-sm text-muted-foreground">Или используйте ключ доступа</p>}
                    <Button
                      type="button"
                      variant="outline"
                      className="w-full"
                      disabled={submitting}
                      autoFocus={!totpAvailable}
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
                    className="h-12 min-w-0 max-w-full rounded-lg border object-contain"
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="w-full shrink-0 sm:w-auto"
                    disabled={submitting}
                    onClick={() => void refreshCaptcha()}
                    title="Обновить капчу"
                    aria-label="Обновить капчу"
                  >
                    <RefreshCw size={16} aria-hidden />
                    Обновить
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
            {needs2FA && (
              <Button type="button" variant="ghost" className="w-full" disabled={submitting} onClick={resetTwoFactorStep}>
                Вернуться к вводу пароля
              </Button>
            )}
          </form>
          {!needs2FA && (tgOidcStartUrl || tgLegacyEnabled) && (
            <div className="mt-4 space-y-3 border-t pt-4">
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
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
