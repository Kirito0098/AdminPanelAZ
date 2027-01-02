import { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2, TerminalSquare } from 'lucide-react'
import { openAwg2InstallStream, type StreamHandle } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button, type ButtonProps } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNotifications } from '@/context/NotificationContext'
import { AWG2_PRESETS, AWG2_TEMPLATES } from './utils'

export const AWG2_MAX_LOG_LINES = 2000
const AWG2_STALL_TIMEOUT_MS = 90_000

export function appendLogLine(lines: string[], line: string, max = AWG2_MAX_LOG_LINES): string[] {
  if (lines.length < max) return [...lines, line]
  return [...lines.slice(lines.length - max + 1), line]
}

export function isStreamStalled(lastEventAt: number, now: number, timeoutMs = AWG2_STALL_TIMEOUT_MS): boolean {
  return now - lastEventAt >= timeoutMs
}

interface Awg2InstallDialogProps {
  mode: 'install' | 'update'
  triggerLabel: string
  nodeId?: number | null
  nodeLabel?: string
  portsSupported?: boolean
  triggerVariant?: ButtonProps['variant']
  /** HA replica: установка/обновление слоя недоступны. */
  disabled?: boolean
  onCompleted?: () => void
}

export default function Awg2InstallDialog({
  mode,
  triggerLabel,
  nodeId,
  nodeLabel,
  portsSupported = false,
  triggerVariant = 'default',
  disabled = false,
  onCompleted,
}: Awg2InstallDialogProps) {
  const { success } = useNotifications()
  const [azPort, setAzPort] = useState('')
  const [vpnPort, setVpnPort] = useState('')
  const manual = mode === 'install' && portsSupported && Boolean(azPort || vpnPort)
  const invalid = manual && (Number(azPort) === Number(vpnPort) ||
    [azPort, vpnPort].some((p) => !/^\d{4,5}$/.test(p) || Number(p) < 1024 || Number(p) > 65535))
  const streamRef = useRef<StreamHandle | null>(null)
  const [open, setOpen] = useState(false)
  const [running, setRunning] = useState(false)
  const [preset, setPreset] = useState<string>('medium')
  const [template, setTemplate] = useState<string>('web')
  const [logLines, setLogLines] = useState<string[]>([])
  const [lastError, setLastError] = useState<string | null>(null)
  const [finished, setFinished] = useState<{ success: boolean; returnCode?: number | null } | null>(null)
  const [stalled, setStalled] = useState(false)
  const lastEventAtRef = useRef(Date.now())
  const errorRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (lastError || finished?.success === false) errorRef.current?.focus()
  }, [lastError, finished])

  const closeStream = useCallback(() => {
    streamRef.current?.close()
    streamRef.current = null
  }, [])

  useEffect(() => () => closeStream(), [closeStream])

  const handleOpenChange = (nextOpen: boolean) => {
    if (running && !stalled) return
    setOpen(nextOpen)
    if (!nextOpen) {
      if (running) {
        closeStream()
        setRunning(false)
      }
      setStalled(false)
      setLastError(null)
      setFinished(null)
      setLogLines([])
      setAzPort('')
      setVpnPort('')
    }
  }

  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => {
      if (isStreamStalled(lastEventAtRef.current, Date.now())) setStalled(true)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [running])

  const handleStart = () => {
    if (invalid || disabled || running || finished?.success) return
    closeStream()
    setLastError(null)
    setFinished(null)
    setLogLines([])
    setStalled(false)
    lastEventAtRef.current = Date.now()
    setRunning(true)

    streamRef.current = openAwg2InstallStream(
      mode === 'install'
        ? {
            mode,
            expectedNodeId: nodeId,
            ports: manual ? [Number(azPort), Number(vpnPort)] : undefined,
            preset,
            template,
          }
        : { mode, expectedNodeId: nodeId },
      (event) => {
        lastEventAtRef.current = Date.now()
        setStalled(false)
        if (event.event === 'start') {
          const argv = event.argv
          if (argv?.length) {
            setLogLines((prev) => appendLogLine(prev, `$ ${argv.join(' ')}`))
          }
          return
        }
        if (event.event === 'log') {
          const line = event.line
          if (line) {
            setLogLines((prev) => appendLogLine(prev, line))
          }
          return
        }
        if (event.event === 'done') {
          closeStream()
          setRunning(false)
          setFinished({ success: event.success, returnCode: event.return_code })
          if (event.success) {
            if (mode === 'install') success('AWG 2.0 успешно установлен')
            onCompleted?.()
          }
          return
        }
        if (event.event === 'error') {
          closeStream()
          setRunning(false)
          setLastError(event.detail || 'Ошибка потока AWG 2.0')
        }
      },
      (message) => {
        closeStream()
        setStalled(false)
        setRunning(false)
        setLastError(message)
      },
    )
  }

  return (
    <>
      <Button variant={triggerVariant} size="sm" onClick={() => setOpen(true)} disabled={disabled}>
        {running ? <Loader2 className="animate-spin" /> : <TerminalSquare className="h-4 w-4" />}
        {triggerLabel}
      </Button>

      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent data-aw-dialog="">
          <DialogHeader>
            <DialogTitle>{mode === 'install' ? 'Установить AWG 2.0 из панели' : 'Обновить слой AWG 2.0'}</DialogTitle>
            <DialogDescription>
              {mode === 'install'
                ? 'Базовую установку AntiZapret и перезагрузку выполняйте по SSH.'
                : 'Профили и UDP-порты сохранятся. Реплики обновляются отдельно.'}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 [overflow-wrap:anywhere]">
            {nodeLabel && <p className="text-sm">Только этот узел: <strong>{nodeLabel}</strong></p>}
            {mode === 'install' && (portsSupported ? (
              <fieldset className="aw-ports space-y-2" disabled={running}>
                <legend className="text-sm font-medium">UDP-порты</legend>
                <p className="text-sm text-muted-foreground">Оставьте оба поля пустыми для автоматического выбора.</p>
                <div className="grid grid-cols-2 gap-3">
                  <Label className="grid min-w-0 gap-2">AntiZapret
                    <Input inputMode="numeric" placeholder="Авто" value={azPort}
                      onChange={(e) => setAzPort(e.target.value)} />
                  </Label>
                  <Label className="grid min-w-0 gap-2">VPN
                    <Input inputMode="numeric" placeholder="Авто" value={vpnPort}
                      onChange={(e) => setVpnPort(e.target.value)} />
                  </Label>
                </div>
                {invalid && <p role="alert" className="text-sm text-destructive">Укажите два разных порта от 1024 до 65535.</p>}
              </fieldset>
            ) : <p className="text-sm">Порты выберет установщик. Для ручного выбора обновите агент узла.</p>)}

            {mode === 'install' && (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="awg2-install-preset">Пресет</Label>
                  <Select value={preset} onValueChange={setPreset} disabled={running}>
                    <SelectTrigger id="awg2-install-preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {AWG2_PRESETS.map((item) => (
                        <SelectItem key={item.value} value={item.value}>
                          {item.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="awg2-install-template">Шаблон</Label>
                  <Select value={template} onValueChange={setTemplate} disabled={running}>
                    <SelectTrigger id="awg2-install-template">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {AWG2_TEMPLATES.map((item) => (
                        <SelectItem key={item.value} value={item.value}>
                          {item.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            {stalled && (
              <SettingsAlert variant="warning" title="Поток молчит">
                Последние 90 с событий нет — вероятно, агент завис. Операция на узле продолжается. Прервите просмотр и
                проверьте узел вручную.
              </SettingsAlert>
            )}

            {(lastError || finished?.success === false) && (
              <div ref={errorRef} tabIndex={-1} role="alert">
                <SettingsAlert variant="danger" title="Ошибка">
                  {lastError || `Операция завершилась с кодом ${finished?.returnCode ?? '—'}`}
                </SettingsAlert>
              </div>
            )}

            {finished?.success && (
              <SettingsAlert variant="info" title="Готово">
                {mode === 'install' ? 'Установка завершена успешно.' : 'Обновление завершено успешно.'}
              </SettingsAlert>
            )}

            <div className="space-y-2">
              <p className="text-sm font-medium">Лог выполнения</p>
              <pre className="aw-log overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed">
                {logLines.length > 0
                  ? logLines.join('\n')
                  : running
                    ? 'Открываем поток...'
                    : 'Лог появится после запуска операции.'}
              </pre>
            </div>
          </div>

          <DialogFooter className="aw-foot">
            {stalled && (
              <Button type="button" variant="outline" onClick={() => handleOpenChange(false)}>
                Прервать просмотр
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              disabled={running && !stalled}
              onClick={() => handleOpenChange(false)}
            >
              Закрыть
            </Button>
            <Button type="button" disabled={running || invalid || disabled || finished?.success} onClick={handleStart}>
              {running ? (
                <>
                  <Loader2 className="animate-spin" />
                  Выполняется...
                </>
              ) : (
                triggerLabel
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
