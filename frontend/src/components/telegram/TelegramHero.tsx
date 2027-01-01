import { useState } from 'react'
import TelegramPreview from './TelegramPreview'
import { RefreshCw, BookOpen } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { DOCS } from '@/lib/docsUrls'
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
    return {
      label: 'Вход через Telegram выключен',
      variant: 'secondary' as const,
      dot: 'bg-muted-foreground',
    }
  }
  if (tg.loginConfigured) {
    return { label: 'Настроен', variant: 'success' as const, dot: 'bg-emerald-500' }
  }
  return { label: 'Настройка не завершена', variant: 'warning' as const, dot: 'bg-amber-500' }
}

export default function TelegramHero({ tg }: TelegramHeroProps) {
  const { confirm, dialogProps } = useConfirmDialog()
  const status = overallStatus(tg)
  const [diagnose, setDiagnose] = useState(false)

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
    <header className="tg-head">
      <div>
        <div className="flex items-center gap-3">
          <h1>Telegram</h1>
          {!tg.loading && <Badge variant={status.variant}>{status.label}</Badge>}
        </div>
        <p>
          {tg.settings?.bot_username ? '@' + tg.settings.bot_username.replace(/^@/, '') + ' · ' : ''}Общие
          настройки панели
        </p>
      </div>
      <div className="tg-tools">
        <Button
          size="sm"
          variant="outline"
          disabled={!tg.settings || tg.loading}
          onClick={() => setDiagnose(true)}
        >
          Диагностика
        </Button>
        {diagnose && <TelegramPreview view={{ mode: 'diagnostics' }} close={() => setDiagnose(false)} />}
        <a href={DOCS.telegram} target="_blank" rel="noreferrer">
          <BookOpen size={15} />
          Инструкция
        </a>
        <Button variant="outline" size="sm" onClick={refresh} disabled={tg.loading}>
          <RefreshCw size={15} />
          {tg.loadError ? 'Повторить' : 'Обновить'}
        </Button>
      </div>
      <ConfirmDialogHost dialogProps={dialogProps} />
    </header>
  )
}
