import { RefreshCw, Send } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { DOCS } from '@/lib/docsUrls'
import { cn } from '@/lib/utils'
import type { TelegramSettingsHook } from './useTelegramSettings'

interface TelegramHeroProps {
  tg: TelegramSettingsHook
}

function overallStatus(tg: TelegramSettingsHook) {
  if (tg.loadError && !tg.settings) {
    return { label: 'Не удалось загрузить', variant: 'destructive' as const, dot: 'bg-destructive' }
  }
  if (!tg.settings?.bot_token_set) {
    return { label: 'Не настроен', variant: 'secondary' as const, dot: 'bg-muted-foreground' }
  }
  if (tg.interactiveEnabled && !tg.commandsConnected) {
    return { label: 'Нужно подключить бота', variant: 'warning' as const, dot: 'bg-amber-500' }
  }
  if (tg.interactiveEnabled && tg.relayError) {
    return { label: 'Узел не отвечает', variant: 'warning' as const, dot: 'bg-amber-500' }
  }
  if (tg.settings?.auth_method === 'none') {
    return { label: 'Вход через Telegram выключен', variant: 'secondary' as const, dot: 'bg-muted-foreground' }
  }
  if (tg.loginConfigured) {
    return { label: 'Всё работает', variant: 'success' as const, dot: 'bg-emerald-500' }
  }
  return { label: 'Настройка не завершена', variant: 'warning' as const, dot: 'bg-amber-500' }
}

export default function TelegramHero({ tg }: TelegramHeroProps) {
  const { confirm, dialogProps } = useConfirmDialog()
  const status = overallStatus(tg)
  const botLabel = tg.botUsername ? `@${tg.botUsername.replace(/^@/, '')}` : null

  const refresh = () => {
    if (!tg.hasUnsavedChanges) {
      void tg.load()
      return
    }
    confirm({
      title: 'Обновить и потерять изменения?',
      description: 'Несохранённые настройки Telegram будут заменены данными с сервера.',
      confirmLabel: 'Сбросить и обновить',
      destructive: true,
      onConfirm: () => void tg.load(),
    })
  }

  return (
    <PageSectionHeader
      card
      icon={Send}
      title="Telegram"
      iconClassName="bg-sky-500/10 text-sky-600 dark:text-sky-400"
      titleAddon={
        tg.loading ? (
          <Skeleton className="h-6 w-24 rounded-full" />
        ) : (
          <Badge variant={status.variant} className="gap-1.5">
            <span
              className={cn(
                'h-2 w-2 rounded-full',
                status.dot,
                status.variant === 'success' && 'animate-pulse',
              )}
            />
            {status.label}
          </Badge>
        )
      }
      description={
        botLabel ? (
          <>
            Ваш бот: <span className="font-mono text-foreground">{botLabel}</span>
            {tg.settings?.bot_token_set && (
              <span className="text-muted-foreground/60">
                {' '}
                · {tg.relayEnabled ? 'связь с Telegram через узел' : 'подключён к панели'}
              </span>
            )}
          </>
        ) : (
          'Вход через Telegram, мобильное приложение и уведомления о событиях'
        )
      }
      docsHref={DOCS.telegram}
      actions={
        <>
          <ConfirmDialogHost dialogProps={dialogProps} />
          <Button variant="outline" size="sm" onClick={refresh} disabled={tg.loading}>
            <RefreshCw className={cn('mr-1.5 h-4 w-4', tg.loading && 'animate-spin')} />
            {tg.loadError ? 'Повторить' : 'Обновить'}
          </Button>
        </>
      }
    />
  )
}
