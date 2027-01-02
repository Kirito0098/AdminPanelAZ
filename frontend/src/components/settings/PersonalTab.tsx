import { FormEvent, useState, useEffect } from 'react'
import {
  Clock,
  KeyRound,
  Moon,
  SlidersHorizontal,
  Save,
  ShieldCheck,
  Sun,
  ChevronRight,
  Fingerprint,
  Smartphone,
} from 'lucide-react'
import TwoFactorTab from '@/components/settings/TwoFactorTab'
import PasskeysTab from '@/components/settings/PasskeysTab'
import PersonalTelegramCard from '@/components/settings/PersonalTelegramCard'
import NocScheduleCard from '@/components/settings/NocScheduleCard'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import AppDialog from '@/components/shared/AppDialog'
import './personal.css'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useTimezone } from '@/context/TimezoneContext'
import { getTimeZoneLabel } from '@/lib/datetime'
import { PASSWORD_POLICY_HINT } from '@/lib/passwordPolicy'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'

const AUTO_TZ = '__auto__'

interface PersonalTabProps {
  theme: 'light' | 'dark'
  onThemeChange: (theme: 'light' | 'dark') => void
  currentPwd: string
  newPwd: string
  onCurrentPwdChange: (value: string) => void
  onNewPwdChange: (value: string) => void
  onChangePassword: (e: FormEvent) => void | Promise<void>
}

export default function PersonalTab({
  theme,
  onThemeChange,
  currentPwd,
  newPwd,
  onCurrentPwdChange,
  onNewPwdChange,
  onChangePassword,
}: PersonalTabProps) {
  const { timeZone, effectiveTimeZone, browserTimeZone, options, setTimeZone } = useTimezone()
  const { isEnabled } = useFeatureModules()
  const { user } = useAuth()

  const [now, tick] = useState(() => new Date())
  useIntervalWhenVisible(() => tick(new Date()), 15000, { runOnMount: true })
  const [mode, setMode] = useState<'password' | 'totp' | 'keys' | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [showNewPwd, setShowNewPwd] = useState(false)
  const [busy, setBusy] = useState(false)
  const [confirmCodes, setConfirmCodes] = useState(false)
  const [codes, setCodes] = useState(false)
  const [totp, setTotp] = useState(user?.totp_enabled)
  const [count, setCount] = useState<number | null>(null)
  const [submitted, setSubmitted] = useState(false)
  useEffect(() => {
    if (mode === 'password' && submitted && !newPwd && !currentPwd) {
      setSubmitted(false)
      setShowNewPwd(false)
      setMode(null)
    }
  }, [mode, submitted, newPwd, currentPwd])
  const rows = [
    { id: 'password', title: 'Пароль', hint: 'Изменить пароль для входа', icon: KeyRound },
    {
      id: 'totp',
      title: 'Двухфакторная аутентификация',
      hint: totp == null ? 'Приложение и резервные коды' : totp ? 'Включена' : 'Выключена',
      icon: Smartphone,
    },
    {
      id: 'keys',
      title: 'Ключи доступа',
      hint: count == null ? 'Отпечаток пальца или ключ безопасности' : 'Зарегистрировано ключей · ' + count,
      icon: Fingerprint,
    },
  ] as const
  const close = (confirmed = false) => {
    if (submitting || busy) return
    if (codes && !confirmed) return setConfirmCodes(true)
    setConfirmCodes(false)
    if (mode === 'password') {
      onCurrentPwdChange('')
      onNewPwdChange('')
      setShowNewPwd(false)
    }
    setCodes(false)
    setSubmitted(false)
    setMode(null)
  }
  return (
    <div className="pf-grid">
      <section>
        <header>
          <SlidersHorizontal size={17} />
          <h2>Интерфейс</h2>
          <time>
            <Clock size={14} />
            {now.toLocaleTimeString('ru-RU', { timeZone: effectiveTimeZone, hour: '2-digit', minute: '2-digit' })}
          </time>
        </header>
        <div className="pf-body">
          <div className="pf-fields">
            <fieldset>
              <legend>Тема</legend>
              <div className="pf-themes">
                {(['light', 'dark'] as const).map((v) => {
                  const Icon = v === 'light' ? Sun : Moon
                  return (
                    <label key={v} data-selected={v === theme}>
                      <input
                        className="sr-only"
                        type="radio"
                        name="panel-theme"
                        checked={v === theme}
                        onChange={() => onThemeChange(v)}
                      />
                      <Icon size={16} />
                      {v === 'light' ? 'Светлая' : 'Тёмная'}
                    </label>
                  )
                })}
              </div>
            </fieldset>
            <div>
              <Label htmlFor="timezone-select">Часовой пояс</Label>
              <Select
                value={timeZone || AUTO_TZ}
                onValueChange={(value) => setTimeZone(value === AUTO_TZ ? '' : value)}
              >
                <SelectTrigger id="timezone-select">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={AUTO_TZ}>
                    Как в браузере ({browserTimeZone} · {getTimeZoneLabel(browserTimeZone)})
                  </SelectItem>
                  {options.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
        </div>
      </section>
      <section>
        <header>
          <ShieldCheck size={17} />
          <h2>Вход и безопасность</h2>
        </header>
        <div className="pf-body">
          {rows.map(({ id, title, hint, icon: Icon }) => (
            <button className="pf-row" type="button" key={id} onClick={() => setMode(id)}>
              <Icon size={17} />
              <span>
                <b>{title}</b>
                <small data-ok={id === 'totp' && totp}>{hint}</small>
              </span>
              <ChevronRight size={16} />
            </button>
          ))}
        </div>
      </section>
      {user?.role === 'admin' && <NocScheduleCard />}
      {isEnabled('telegram') && user && <PersonalTelegramCard />}
      <ConfirmDialog open={confirmCodes} onOpenChange={setConfirmCodes}
        title="Резервные коды сохранены?" description="После закрытия вы не сможете снова увидеть эти коды."
        confirmLabel="Коды сохранены" cancelLabel="Вернуться к кодам" onConfirm={() => close(true)} />
      {mode && (
        <AppDialog
          open
          size="lg"
          className="pf-modal"
          title={rows.find((row) => row.id === mode)?.title}
          onOpenChange={(v) => {
            if (!v) close()
          }}
        >
          {mode === 'password' && (
            <form
              noValidate
              onSubmit={async (e) => {
                e.preventDefault()
                if (submitting) return
                setSubmitting(true)
                try {
                  await onChangePassword(e)
                  setSubmitted(true)
                } finally {
                  setSubmitting(false)
                }
              }}
              className="space-y-4"
            >
              <div className="grid gap-3">
                <div className="flex flex-col space-y-2">
                  <Label htmlFor="currentPwd">Текущий пароль</Label>
                  <Input
                    id="currentPwd"
                    disabled={submitting}
                    type="password"
                    value={currentPwd}
                    onChange={(e) => onCurrentPwdChange(e.target.value)}
                    autoComplete="current-password"
                    className="w-full"
                  />
                </div>
                <div className="flex flex-col space-y-2">
                  <Label htmlFor="newPwd">Новый пароль</Label>
                  <Input
                    id="newPwd"
                    disabled={submitting}
                    type={showNewPwd ? 'text' : 'password'}
                    value={newPwd}
                    onChange={(e) => onNewPwdChange(e.target.value)}
                    autoComplete="new-password"
                    className="w-full"
                  />
                  <label className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Checkbox checked={showNewPwd} onCheckedChange={(value) => setShowNewPwd(value === true)} />
                    Показать новый пароль
                  </label>
                </div>
              </div>
              <div className="flex flex-col-reverse gap-3 border-t border-border/70 pt-4 sm:flex-row sm:items-center sm:justify-between">
                <p className="text-xs text-muted-foreground">{PASSWORD_POLICY_HINT}</p>
                <Button
                  type="submit"
                  disabled={submitting || !currentPwd || !newPwd}
                  className="w-full gap-1.5 sm:w-auto sm:shrink-0"
                >
                  <Save size={16} />
                  Сохранить пароль
                </Button>
              </div>
            </form>
          )}
          {mode === 'totp' && <TwoFactorTab onBusy={setBusy} onCodes={setCodes} onEnabled={setTotp} />}
          {mode === 'keys' && <PasskeysTab onBusy={setBusy} onCount={setCount} />}
        </AppDialog>
      )}
    </div>
  )
}
