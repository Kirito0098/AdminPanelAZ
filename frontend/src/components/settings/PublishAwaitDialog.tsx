import { CheckCircle2, ExternalLink, Loader2, Rocket } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { PUBLISH_CONFIRM_NOTICE, PUBLISH_RESTART_WAIT_NOTICE } from '@/components/settings/publishWizardUi'

export type PublishAwaitDialogState = {
  accessUrl: string
  status: 'running' | 'completed' | 'failed'
  message?: string
  /** Сервер отказал до начала работ: адрес панели не менялся. */
  notStarted?: boolean
  restartCommand?: string
  allowDismissWhileRunning?: boolean
}

interface PublishAwaitDialogProps {
  state: PublishAwaitDialogState | null
  onDismiss: () => void
}

export default function PublishAwaitDialog({ state, onDismiss }: PublishAwaitDialogProps) {
  if (!state) return null

  const closable = state.status !== 'running' || state.allowDismissWhileRunning === true
  const accessUrl = state.accessUrl.trim()

  const handleOpenChange = (open: boolean) => {
    if (!open && closable) onDismiss()
  }

  return (
    <Dialog open onOpenChange={handleOpenChange}>
      <DialogContent
        className="pd-dialog flex max-h-[min(90dvh,40rem)] w-full flex-col gap-0 overflow-hidden p-4 sm:max-w-lg"
        hideClose={!closable}
        onPointerDownOutside={(event) => {
          if (!closable) event.preventDefault()
        }}
        onEscapeKeyDown={(event) => {
          if (!closable) event.preventDefault()
        }}
      >
        <DialogHeader className="shrink-0">
          <DialogTitle className="flex items-center gap-2.5">
            <span
              className={cn(
                'flex h-9 w-9 shrink-0 items-center justify-center rounded-lg',
                state.status === 'running' && 'bg-primary/10 text-primary',
                state.status === 'completed' && 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
                state.status === 'failed' && 'bg-destructive/10 text-destructive',
              )}
            >
              {state.status === 'running' && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
              {state.status === 'completed' && <CheckCircle2 className="h-4 w-4" aria-hidden />}
              {state.status === 'failed' && <Rocket className="h-4 w-4" aria-hidden />}
            </span>
            {state.status === 'running' && 'Публикация запущена'}
            {state.status === 'completed' && 'Подтвердите доступ к панели'}
            {state.status === 'failed' &&
              (state.notStarted ? 'Публикация не началась' : 'Публикация остановилась с ошибкой')}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {state.status === 'running'
              ? 'Проверьте новый адрес панели после применения настроек'
              : state.message || 'Статус публикации панели'}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto text-sm leading-relaxed">
          {state.status === 'running' && (
            <>
              <p>{state.message || 'Настройки применяются на сервере. Это может занять несколько минут.'}</p>
              {accessUrl ? (
                <div className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2.5">
                  <p className="text-xs text-muted-foreground">Если связь прервалась, проверьте новый адрес:</p>
                  <a className="mt-1 block break-all font-mono text-sm text-primary underline" href={accessUrl}
                    target="_blank" rel="noopener noreferrer">{accessUrl}</a>
                </div>
              ) : null}
              <p className="text-muted-foreground">{PUBLISH_RESTART_WAIT_NOTICE}</p>
            </>
          )}

          {state.status === 'completed' && (
            <>
              <p>{state.message || 'Настройки применены.'}</p>
              {state.restartCommand ? (
                <p className="rounded-lg border border-border/70 bg-muted/30 px-3 py-2 font-mono text-xs">{state.restartCommand}</p>
              ) : null}
              {accessUrl ? (
                <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 px-3 py-2.5">
                  <p className="text-xs text-muted-foreground">Откройте панель по адресу:</p>
                  <p className="mt-1 break-all font-mono text-sm text-primary">{accessUrl}</p>
                </div>
              ) : null}
              <p className="text-muted-foreground">{PUBLISH_RESTART_WAIT_NOTICE}</p>
            </>
          )}

          {state.status !== 'failed' && <p className="font-medium">{PUBLISH_CONFIRM_NOTICE}</p>}

          {state.status === 'failed' && (
            <>
              <p className="text-destructive">{state.message || 'Попробуйте ещё раз через минуту.'}</p>
              <p className="text-muted-foreground">
                {state.notStarted
                  ? 'Настройки не изменились, панель работает по прежнему адресу.'
                  : `Панель отвечает по адресу ${window.location.origin}. Если он перестанет открываться, на сервере выполните sudo adminpanelaz и выберите проверку панели.`}
              </p>
            </>
          )}
        </div>

        {closable && (
          <DialogFooter className="shrink-0 gap-2 sm:gap-0">
            {state.status === 'completed' && accessUrl ? (
              <Button asChild>
                <a href={accessUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={16} />
                  Открыть панель
                </a>
              </Button>
            ) : null}
            <Button type="button" variant={state.status === 'completed' ? 'outline' : 'default'} onClick={onDismiss}>
              {state.status === 'completed' ? 'Закрыть' : 'Понятно'}
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  )
}
