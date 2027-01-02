import {
  AlertCircle,
  CheckCircle2,
  FileKey,
  Link2,
  Loader2,
  Send,
  Settings2,
  UserRound,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import MiniPlatformPicker from '@/tg-mini/components/MiniPlatformPicker'
import MiniProfileFilePicker from '@/tg-mini/components/MiniProfileFilePicker'
import ConfigManagePanel from '@/tg-mini/components/ConfigManagePanel'
import type { InstallPlatform, TgMiniConfig, TgMiniConfigFile, User } from '@/types'
import { useEffect, useState, type ReactNode } from 'react'

export type ConfigFeedback = { tone: 'success' | 'error' | 'info'; text: string; sent?: boolean }

type SheetTab = 'delivery' | 'manage'

interface ConfigActionDialogProps {
  downloads?: boolean
  config: TgMiniConfig | null
  files: TgMiniConfigFile[]
  selectedPath: string
  onSelectedPathChange: (path: string) => void
  platform: InstallPlatform
  onPlatformChange: (platform: InstallPlatform) => void
  loading: boolean
  actionLoading: boolean
  feedback: ConfigFeedback | null
  isForeignConfig: boolean
  ownerLabel: string | null
  canManage: boolean
  isAdmin: boolean
  users: User[]
  onClose: () => void
  onSend: (destination: 'self' | 'owner') => void
  onConfigDeleted: () => void
  onConfigUpdated: () => void
}

function FeedbackBanner({ feedback }: { feedback: ConfigFeedback }) {
  return (
    <div
      className={cn(
        'tg-mini-feedback',
        feedback.tone === 'success' && 'is-success',
        feedback.tone === 'error' && 'is-error',
        feedback.tone === 'info' && 'is-info',
      )}
      role="status"
    >
      {feedback.tone === 'success' ? (
        <CheckCircle2 size={18} className="shrink-0" aria-hidden />
      ) : feedback.tone === 'error' ? (
        <AlertCircle size={18} className="shrink-0" aria-hidden />
      ) : (
        <Link2 size={18} className="shrink-0 opacity-70" aria-hidden />
      )}
      <p className="text-sm leading-snug">{feedback.text}</p>
    </div>
  )
}

function StepCard({
  step,
  title,
  children,
}: {
  step?: number
  title: string
  children: ReactNode
}) {
  return (
    <section className="tg-mini-step-card">
      <div className="tg-mini-step-card-head">
        {step != null && <span className="tg-mini-step-badge">{step}</span>}
        <h3 className="tg-mini-step-title">{title}</h3>
      </div>
      <div className="tg-mini-step-card-body">{children}</div>
    </section>
  )
}

export default function ConfigActionDialog({
  downloads = true,
  config,
  files,
  selectedPath,
  onSelectedPathChange,
  platform,
  onPlatformChange,
  loading,
  actionLoading,
  feedback,
  isForeignConfig,
  ownerLabel,
  canManage,
  isAdmin,
  users,
  onClose,
  onSend,
  onConfigDeleted,
  onConfigUpdated,
}: ConfigActionDialogProps) {
  const [sentSuccess, setSentSuccess] = useState(false)
  const [activeTab, setActiveTab] = useState<SheetTab>('delivery')

  useEffect(() => {
    setSentSuccess(false)
    setActiveTab('delivery')
  }, [config?.id])

  useEffect(() => {
    if (feedback?.tone === 'success' && feedback.sent) {
      setSentSuccess(true)
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
    }
  }, [feedback])

  const ownerBlocked = isForeignConfig && config?.owner_telegram_linked === false
  const canAct = files.length > 0 && Boolean(selectedPath) && !loading && !ownerBlocked
  const manage = canManage && (!downloads || activeTab === 'manage')
  const showDeliveryFooter = downloads && !manage && !loading

  return (
    <Dialog open={Boolean(config)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="tg-mini-dialog-sheet tg-mini-config-sheet max-w-lg gap-0 p-0 sm:rounded-t-2xl">
        <div className="tg-mini-sheet-handle" aria-hidden />

        <header className="tg-mini-config-hero">
          <div className="tg-mini-config-hero-main">
            <span className="tg-mini-config-hero-icon" aria-hidden>
              <FileKey size={20} />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2 pr-6">
                <DialogTitle className="tg-mini-config-hero-title">{config?.client_name}</DialogTitle>
                {config && <ProtocolBadge protocol={config.vpn_type} />}
              </div>
              <DialogDescription className="tg-mini-config-hero-desc">
                {!downloads ? 'Выдача профилей отключена администратором.' : sentSuccess
                  ? 'Конфиг и инструкция отправлены в Telegram'
                  : isForeignConfig
                    ? `Отправка пользователю ${ownerLabel || ''}`.trim()
                    : 'Выберите конфиг и устройство — бот пришлёт файл с инструкцией'}
              </DialogDescription>
            </div>
          </div>

          {downloads && isForeignConfig && ownerLabel && !sentSuccess && (
            <div className="tg-mini-config-hero-chip">
              <UserRound size={14} aria-hidden />
              <span>{ownerLabel}</span>
            </div>
          )}
        </header>

        {downloads && canManage && !sentSuccess && (
          <div className="tg-mini-sheet-tabs" role="tablist" aria-label="Разделы конфига">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'delivery'}
              className={cn('tg-mini-sheet-tab', activeTab === 'delivery' && 'is-active')}
              onClick={() => setActiveTab('delivery')}
            >
              <Send size={16} aria-hidden />
              Получить
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'manage'}
              className={cn('tg-mini-sheet-tab', activeTab === 'manage' && 'is-active')}
              onClick={() => setActiveTab('manage')}
            >
              <Settings2 size={16} aria-hidden />
              Управление
            </button>
          </div>
        )}

        <div className="tg-mini-config-sheet-body">
          {downloads && loading ? (
            <div className="tg-mini-center py-12">
              <Loader2 size={28} className="animate-spin text-muted-foreground" aria-hidden />
              <p className="text-sm text-muted-foreground">Загрузка файлов профиля…</p>
            </div>
          ) : downloads && sentSuccess ? (
            <div className="tg-mini-success-panel">
              <div className="tg-mini-success-icon" aria-hidden>
                <CheckCircle2 size={40} />
              </div>
              <p className="tg-mini-success-title">Готово</p>
              <p className="tg-mini-success-text">
                {isForeignConfig ? 'Бот отправил файл и инструкцию владельцу профиля' : 'Проверьте чат с ботом — там файл профиля и пошаговая установка'}
              </p>
              {feedback && <FeedbackBanner feedback={feedback} />}
              {!isForeignConfig && <Button type="button" variant="outline" className="w-full" onClick={() => window.Telegram?.WebApp.close()}>
                Вернуться в чат с ботом
              </Button>}
            </div>
          ) : downloads && !manage ? (
            <div className="tg-mini-config-steps">
              <StepCard step={1} title="Профиль">
                <MiniProfileFilePicker
                  files={files}
                  selectedPath={selectedPath}
                  onSelectedPathChange={onSelectedPathChange}
                />
              </StepCard>

              {files.length > 0 && (
                <StepCard step={2} title={isForeignConfig ? 'Устройство пользователя' : 'Ваше устройство'}>
                  <MiniPlatformPicker
                    value={platform}
                    onChange={onPlatformChange}
                    label={isForeignConfig ? 'Устройство пользователя' : 'Ваше устройство'}
                  />
                </StepCard>
              )}

              {ownerBlocked && (
                <div className="tg-mini-feedback is-error" role="alert">
                  <AlertCircle size={18} className="shrink-0" aria-hidden />
                  <p className="text-sm">У владельца не привязан Telegram — отправка недоступна</p>
                </div>
              )}

              {feedback && <FeedbackBanner feedback={feedback} />}
            </div>
          ) : (
            canManage &&
            config && (
              <ConfigManagePanel
                config={config}
                isAdmin={isAdmin}
                users={users}
                onDeleted={onConfigDeleted}
                onUpdated={onConfigUpdated}
              />
            )
          )}
        </div>

        {showDeliveryFooter && (
          <footer className="tg-mini-config-sheet-footer">
            {sentSuccess ? (
              <Button type="button" className="w-full" size="lg" onClick={onClose}>
                Закрыть
              </Button>
            ) : (
              <Button
                type="button"
                className="w-full gap-2"
                size="lg"
                disabled={!canAct || actionLoading}
                onClick={() => onSend(isForeignConfig ? 'owner' : 'self')}
              >
                {actionLoading ? (
                  <Loader2 size={18} className="animate-spin" aria-hidden />
                ) : (
                  <Send size={18} aria-hidden />
                )}
                {isForeignConfig ? 'Отправить пользователю' : 'Получить в Telegram'}
              </Button>
            )}
          </footer>
        )}

        {manage && !loading && !sentSuccess && (
          <footer className="tg-mini-config-sheet-footer tg-mini-config-sheet-footer--hint">
            <p className="text-center text-xs text-muted-foreground">
              Изменения применяются сразу на сервере этого конфига
            </p>
          </footer>
        )}
      </DialogContent>
    </Dialog>
  )
}
