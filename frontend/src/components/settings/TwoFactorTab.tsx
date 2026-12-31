import { useEffect, useState } from 'react'
import { Copy, KeyRound, ShieldCheck } from 'lucide-react'
import { ApiError, disable2FA, enable2FA, get2FAStatus, regenerate2FABackupCodes, setup2FA } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { copyText } from '@/lib/clipboard'
import { twoFactorBackupCodesConfirm } from '@/lib/twoFactorConfirm'
import { cn } from '@/lib/utils'

function formatSecretForDisplay(secret: string): string {
  return secret.match(/.{1,4}/g)?.join(' ') ?? secret
}

export default function TwoFactorTab({
  className,
  onBusy,
  onEnabled,
  onCodes,
}: {
  className?: string
  onBusy?: (value: boolean) => void
  onEnabled?: (value: boolean) => void
  onCodes?: (value: boolean) => void
}) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  /** null — состояние с сервера ещё не получено: «Выключена» показывать нельзя. */
  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [backupRemaining, setBackupRemaining] = useState(0)
  const [setupData, setSetupData] = useState<{ secret: string; qr_data_url: string } | null>(null)
  const [verifyCode, setVerifyCode] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')
  const [backupCodes, setBackupCodes] = useState<string[]>([])
  const [regenerateArmed, setRegenerateArmed] = useState(false)
  const [loading, setLoading] = useState(false)
  useEffect(() => onBusy?.(loading), [loading, onBusy])
  useEffect(() => onCodes?.(backupCodes.length > 0), [backupCodes, onCodes])
  useEffect(() => {
    if (enabled != null) onEnabled?.(enabled)
  }, [enabled, onEnabled])
  const backupCodesConfirm = twoFactorBackupCodesConfirm(backupRemaining)

  const load = async () => {
    setLoadError(null)
    try {
      const status = await get2FAStatus()
      setEnabled(status.enabled)
      setBackupRemaining(status.backup_codes_remaining)
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки 2FA'
      setLoadError(message)
      notifyError(message)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const handleSetup = async () => {
    setLoading(true)
    try {
      const data = await setup2FA(currentPassword.trim() || undefined)
      setSetupData({ secret: data.secret, qr_data_url: data.qr_data_url })
      setBackupCodes([])
      success('Отсканируйте QR-код в приложении аутентификатора')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка настройки 2FA')
    } finally {
      setLoading(false)
    }
  }

  const handleEnable = async () => {
    setLoading(true)
    try {
      const res = await enable2FA(verifyCode, currentPassword.trim() || undefined)
      setBackupCodes(res.backup_codes)
      setSetupData(null)
      setVerifyCode('')
      setCurrentPassword('')
      success('2FA включена')
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Неверный код')
    } finally {
      setLoading(false)
    }
  }

  const handleDisable = async () => {
    setLoading(true)
    try {
      await disable2FA(verifyCode, currentPassword.trim() || undefined)
      setVerifyCode('')
      setCurrentPassword('')
      setBackupCodes([])
      success('2FA отключена')
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Неверный код')
    } finally {
      setLoading(false)
    }
  }

  const handleRegenerate = async () => {
    setLoading(true)
    try {
      const res = await regenerate2FABackupCodes(verifyCode, currentPassword.trim() || undefined)
      setBackupCodes(res.backup_codes)
      setVerifyCode('')
      setCurrentPassword('')
      setRegenerateArmed(false)
      success('Резервные коды обновлены')
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Неверный код')
    } finally {
      setLoading(false)
    }
  }

  const confirmRegenerate = () => {
    confirm({
      ...backupCodesConfirm,
      destructive: true,
      onConfirm: () => {
        setVerifyCode('')
        setRegenerateArmed(true)
      },
    })
  }

  const cancelRegenerate = () => {
    setVerifyCode('')
    setRegenerateArmed(false)
  }

  const handleCopySecret = async () => {
    if (!setupData) return
    try {
      const ok = await copyText(setupData.secret)
      if (ok) success('Секретный ключ скопирован')
      else notifyError('Не удалось скопировать ключ')
    } catch {
      notifyError('Не удалось скопировать ключ')
    }
  }

  return (
    <Card className={cn('flex h-full flex-col', className)}>
      <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
        <div className="flex min-w-0 items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <ShieldCheck size={16} aria-hidden />
          </span>
          <div className="min-w-0">
            <CardTitle>Дополнительная защита входа</CardTitle>
            <CardDescription className="mt-0.5">
              Код из приложения на телефоне (Google Authenticator, Яндекс.Ключ и др.)
            </CardDescription>
          </div>
        </div>
        <Badge
          variant={enabled ? 'success' : enabled == null && loadError ? 'destructive' : 'secondary'}
          className="shrink-0"
        >
          {enabled == null ? (loadError ? 'Неизвестно' : 'Загрузка…') : enabled ? 'Включена' : 'Выключена'}
        </Badge>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col space-y-4">
        <InlineProgressBar active={loading} label="Обработка..." />

        {enabled == null &&
          (loadError ? (
            <LoadError title="Не удалось загрузить состояние 2FA" message={loadError} onRetry={() => void load()} />
          ) : (
            <Spinner label="Загрузка..." className="py-4" />
          ))}

        {enabled && backupRemaining > 0 && (
          <p className="rounded-lg border border-border/70 bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
            Резервных кодов осталось: <span className="font-medium text-foreground">{backupRemaining}</span>
          </p>
        )}

        {enabled === false && !setupData && (
          <div className="space-y-3">
            <div className="space-y-2">
              <Label htmlFor="2fa-setup-password">Текущий пароль от панели</Label>
              <Input
                id="2fa-setup-password"
                type="password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                autoComplete="current-password"
              />
              <p className="text-xs text-muted-foreground">
                Если у аккаунта нет пароля — войдите в панель заново и повторите действие.
              </p>
            </div>
            <Button onClick={handleSetup} disabled={loading} className="w-full sm:w-auto">
              <KeyRound size={16} />
              Настроить защиту входа
            </Button>
          </div>
        )}

        {setupData && (
          <div className="space-y-4 rounded-lg border border-border/70 bg-muted/20 p-3 sm:p-4">
            <div className="flex justify-center rounded-lg border border-border/50 bg-white p-4 shadow-sm">
              <img src={setupData.qr_data_url} alt="QR 2FA" className="h-40 w-40" />
            </div>
            <div className="rounded-lg border border-border/70 bg-card p-3">
              <p className="mb-2 text-center text-xs text-muted-foreground">Ключ для ручного ввода</p>
              <div className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-center">
                <code className="select-all flex-1 break-all rounded-lg bg-muted/50 px-3 py-2 text-center font-mono text-sm leading-relaxed tracking-wide">
                  {formatSecretForDisplay(setupData.secret)}
                </code>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="shrink-0"
                  onClick={() => void handleCopySecret()}
                >
                  <Copy size={14} />
                  Копировать
                </Button>
              </div>
            </div>
            <div className="space-y-2">
              <Label htmlFor="2fa-enable-code">Код из приложения</Label>
              <Input
                id="2fa-enable-code"
                value={verifyCode}
                onChange={(e) => setVerifyCode(e.target.value.replace(/\s/g, ''))}
                placeholder="123456"
                maxLength={8}
                className="font-mono"
              />
            </div>
            <Button onClick={handleEnable} disabled={loading || verifyCode.length < 6} className="w-full">
              Подтвердить и включить
            </Button>
          </div>
        )}

        {enabled && (
          <div className="space-y-3 rounded-lg border border-border/70 bg-muted/20 p-3 sm:p-4">
            <div className="space-y-2">
              <Label htmlFor="2fa-password">Текущий пароль от панели</Label>
              <Input
                id="2fa-password"
                type="password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                autoComplete="current-password"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="2fa-code">Код из приложения</Label>
              <Input
                id="2fa-code"
                value={verifyCode}
                onChange={(e) => setVerifyCode(e.target.value.replace(/\s/g, ''))}
                placeholder="123456 или резервный код"
                className="font-mono"
              />
              {regenerateArmed && <p className="text-xs text-muted-foreground">{backupCodesConfirm.codeHint}</p>}
            </div>
            {regenerateArmed ? (
              <div className="flex flex-wrap gap-2 border-t border-border/70 pt-3">
                <Button onClick={handleRegenerate} disabled={loading || !verifyCode}>
                  {backupCodesConfirm.submitLabel}
                </Button>
                <Button variant="outline" onClick={cancelRegenerate} disabled={loading}>
                  Отмена
                </Button>
              </div>
            ) : (
              <div className="flex flex-wrap gap-2 border-t border-border/70 pt-3">
                <Button variant="destructive" onClick={handleDisable} disabled={loading}>
                  Отключить защиту входа
                </Button>
                <Button variant="outline" onClick={confirmRegenerate} disabled={loading}>
                  Новые резервные коды
                </Button>
              </div>
            )}
          </div>
        )}

        {backupCodes.length > 0 && (
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 sm:p-4">
            <p className="mb-2 text-sm font-medium">Сохраните резервные коды (одноразовые):</p>
            <ul className="grid grid-cols-1 gap-1.5 font-mono text-xs sm:grid-cols-2 md:grid-cols-3">
              {backupCodes.map((c) => (
                <li key={c} className="break-all rounded-md bg-background/60 px-2 py-1 text-center">
                  {c}
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
      <ConfirmDialogHost dialogProps={dialogProps} />
    </Card>
  )
}
