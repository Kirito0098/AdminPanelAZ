import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Globe2, Loader2, RefreshCw, Save } from 'lucide-react'
import { ApiError, getDdnsSettings, runDdnsUpdate, updateDdnsSettings } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import ToggleRow from '@/components/settings/ToggleRow'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNotifications } from '@/context/NotificationContext'
import type { DdnsProvider, DdnsSettings } from '@/types'

type Props = {
  /** Prefill publish wizard domain when empty and DDNS FQDN is known. */
  onSuggestDomain?: (domain: string) => void
}

function applySettingsToForm(data: DdnsSettings) {
  return {
    provider: (data.provider || 'none') as DdnsProvider,
    subdomain: data.subdomain || '',
    token: data.token_configured ? data.token_masked || '****' : '',
    hostname: data.hostname || data.domain || '',
    username: data.username || '',
    password: data.password_configured ? data.password_masked || '****' : '',
    enableTimer: data.timer_enabled,
  }
}

export default function DdnsSettingsCard({ onSuggestDomain }: Props) {
  const { success, error: notifyError } = useNotifications()
  const onSuggestDomainRef = useRef(onSuggestDomain)
  onSuggestDomainRef.current = onSuggestDomain
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [updating, setUpdating] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [settings, setSettings] = useState<DdnsSettings | null>(null)
  const [provider, setProvider] = useState<DdnsProvider>('none')
  const [subdomain, setSubdomain] = useState('')
  const [token, setToken] = useState('')
  const [hostname, setHostname] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [enableTimer, setEnableTimer] = useState(true)

  const hydrate = useCallback((data: DdnsSettings) => {
    setSettings(data)
    const form = applySettingsToForm(data)
    setProvider(form.provider)
    setSubdomain(form.subdomain)
    setToken(form.token)
    setHostname(form.hostname)
    setUsername(form.username)
    setPassword(form.password)
    setEnableTimer(form.enableTimer)
    if (data.configured && data.domain) {
      onSuggestDomainRef.current?.(data.domain)
    }
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const data = await getDdnsSettings()
      hydrate(data)
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить DDNS'
      setLoadError(message)
    } finally {
      setLoading(false)
    }
  }, [hydrate])

  useEffect(() => {
    void load()
  }, [load])

  const form = settings ? applySettingsToForm(settings) : null
  const dirty =
    !!form &&
    (provider !== form.provider ||
      subdomain !== form.subdomain ||
      token !== form.token ||
      hostname !== form.hostname ||
      username !== form.username ||
      password !== form.password ||
      enableTimer !== form.enableTimer)
  useUnsavedGuard(dirty)
  async function handleSave(event: FormEvent) {
    event.preventDefault()
    if (saving || updating || !settings) return
    if (provider === 'duckdns') {
      const sub = subdomain.trim().replace(/\.duckdns\.org$/i, '')
      if (!sub) {
        notifyError('Укажите поддомен DuckDNS')
        return
      }
      if (!token.trim()) {
        notifyError('Укажите DuckDNS token')
        return
      }
    }
    if (provider === 'noip') {
      if (!hostname.trim()) {
        notifyError('Укажите hostname No-IP')
        return
      }
      if (!username.trim()) {
        notifyError('Укажите логин No-IP')
        return
      }
      if (!password.trim()) {
        notifyError('Укажите пароль No-IP')
        return
      }
    }

    setSaving(true)
    try {
      const resp = await updateDdnsSettings({
        provider,
        subdomain: provider === 'duckdns' ? subdomain.trim() : null,
        token: provider === 'duckdns' ? token : null,
        hostname: provider === 'noip' ? hostname.trim() : null,
        username: provider === 'noip' ? username.trim() : null,
        password: provider === 'noip' ? password : null,
        enable_timer: provider === 'none' ? false : enableTimer,
        run_update: provider !== 'none',
      })
      hydrate(resp.settings)
      success(resp.message)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить DDNS')
    } finally {
      setSaving(false)
    }
  }

  async function handleUpdateNow() {
    if (saving || updating || dirty) return
    setUpdating(true)
    try {
      const resp = await runDdnsUpdate()
      hydrate(resp.settings)
      success(resp.message)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось обновить IP')
    } finally {
      setUpdating(false)
    }
  }

  if (loading) {
    return (
      <Card>
        <CardContent className="flex items-center gap-3 py-8 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin text-primary" />
          Загрузка DDNS…
        </CardContent>
      </Card>
    )
  }

  if (loadError) {
    return (
      <Card>
        <CardContent className="space-y-3 py-6">
          <SettingsAlert variant="danger" title="DDNS недоступен">
            {loadError}
          </SettingsAlert>
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            Повторить
          </Button>
        </CardContent>
      </Card>
    )
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Globe2 size={16} aria-hidden />
            </span>
            Динамический DNS
          </CardTitle>
          {settings?.configured ? (
            <Badge variant="success">{settings.domain || settings.provider}</Badge>
          ) : (
            <Badge variant="secondary">не настроен</Badge>
          )}
        </div>
        <CardDescription className="mt-1.5">
          Бесплатный адрес (DuckDNS / No-IP), если нет своего домена. После сохранения укажите этот адрес в
          мастере «Адрес сайта и HTTPS».
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={(e) => void handleSave(e)}>
          <fieldset className="min-w-0 space-y-4" disabled={saving || updating}>
            <div className="space-y-2">
              <Label htmlFor="ddns-provider">Провайдер</Label>
              <Select value={provider} onValueChange={(value) => setProvider(value as DdnsProvider)}>
                <SelectTrigger id="ddns-provider">
                  <SelectValue placeholder="Выберите провайдера" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Не использую DDNS (свой домен или IP)</SelectItem>
                  <SelectItem value="duckdns">DuckDNS (*.duckdns.org)</SelectItem>
                  <SelectItem value="noip">No-IP (*.ddns.net и др.)</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {provider === 'duckdns' && (
              <>
                <SettingsAlert variant="info" title="DuckDNS — два имени">
                  <ol className="list-decimal space-y-1.5 pl-4 text-sm leading-relaxed">
                    <li>
                      Откройте{' '}
                      <a
                        href="https://www.duckdns.org/"
                        target="_blank"
                        rel="noreferrer"
                        className="font-medium underline underline-offset-2"
                      >
                        www.duckdns.org
                      </a>{' '}
                      и войдите в аккаунт.
                    </li>
                    <li>
                      Создайте <strong>два</strong> домена (бесплатно обычно до 5): одно для VPN AntiZapret,
                      другое для панели (например <code className="font-mono">myvpn</code> и{' '}
                      <code className="font-mono">mypanel</code>).
                    </li>
                    <li>
                      Сюда впишите <strong>панельный</strong> поддомен и token со страницы DuckDNS — не то же
                      имя, что в OPENVPN_HOST / WIREGUARD_HOST.
                    </li>
                  </ol>
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                    У DuckDNS у каждого имени один IP. Несколько A-записей на одно имя — это для обычного DNS
                    (свой домен); там так и рекомендуется при двух серверах.
                  </p>
                </SettingsAlert>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2">
                    <Label htmlFor="ddns-subdomain">Поддомен панели (без .duckdns.org)</Label>
                    <Input
                      id="ddns-subdomain"
                      value={subdomain}
                      onChange={(e) => setSubdomain(e.target.value)}
                      placeholder="mypanel"
                      autoComplete="off"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="ddns-token">Token</Label>
                    <Input
                      id="ddns-token"
                      type="password"
                      value={token}
                      onChange={(e) => setToken(e.target.value)}
                      placeholder={settings?.token_configured ? '••••••••' : 'token с duckdns.org'}
                      autoComplete="off"
                    />
                  </div>
                </div>
              </>
            )}

            {provider === 'noip' && (
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2 sm:col-span-2">
                  <Label htmlFor="ddns-hostname">Hostname</Label>
                  <Input
                    id="ddns-hostname"
                    value={hostname}
                    onChange={(e) => setHostname(e.target.value)}
                    placeholder="myvpn.ddns.net"
                    autoComplete="off"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="ddns-username">Логин</Label>
                  <Input
                    id="ddns-username"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    autoComplete="off"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="ddns-password">Пароль</Label>
                  <Input
                    id="ddns-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={settings?.password_configured ? '••••••••' : ''}
                    autoComplete="off"
                  />
                </div>
              </div>
            )}

            {provider !== 'none' && (
              <ToggleRow
                id="ddns-timer"
                label="Автообновление IP"
                description={`systemd timer каждые 5 минут${
                  settings?.timer_detail ? ` — ${settings.timer_detail}` : ''
                }`}
                checked={enableTimer}
                onCheckedChange={setEnableTimer}
              />
            )}

            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={saving || updating} className="gap-2">
                {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save size={16} />}
                {provider === 'none' ? 'Сохранить' : 'Сохранить и обновить IP'}
              </Button>
              {dirty && settings && (
                <Button type="button" variant="outline" onClick={() => hydrate(settings)}>
                  Отменить изменения
                </Button>
              )}
              {settings?.configured && provider !== 'none' && !dirty && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={saving || updating}
                  className="gap-2"
                  onClick={() => void handleUpdateNow()}
                >
                  {updating ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw size={16} />}
                  Обновить IP сейчас
                </Button>
              )}
            </div>
          </fieldset>
        </form>
      </CardContent>
    </Card>
  )
}
