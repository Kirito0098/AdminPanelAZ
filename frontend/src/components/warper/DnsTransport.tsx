import { useCallback, useEffect, useState } from 'react'
import { ApiError, warperExitAction } from '@/api/client'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'

type Transport = 'udp' | 'tcp'
export default function DnsTransport({ disabled }: { disabled: boolean }) {
  const [value, setValue] = useState<Transport>()
  const [problem, setProblem] = useState('')
  const [busy, setBusy] = useState(false)
  const { confirm, dialogProps } = useConfirmDialog()
  const { success, error } = useNotifications()
  const reload = useCallback(async () => {
    setProblem('')
    try {
      const r = await warperExitAction<Transport>('get_dns_transport')
      if (r.data !== 'udp' && r.data !== 'tcp') throw Error()
      setValue(r.data)
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : 'Не удалось определить транспорт DNS')
    }
  }, [])
  useEffect(() => {
    void reload()
  }, [reload])
  function choose(transport: Transport) {
    if (transport === value || disabled || busy) return
    confirm({
      title: 'Переключить DNS на ' + transport.toUpperCase() + '?',
      description:
        'Изменится транспорт DNS основного выхода на этом узле. Во время перезапуска sing-box возможен короткий перерыв связи.',
      confirmLabel: 'Переключить',
      onConfirm: async () => {
        setBusy(true)
        try {
          await warperExitAction('set_dns_transport', { transport })
          const next = await warperExitAction<Transport>('get_dns_transport')
          setValue(next.data)
          if (next.data === transport) success('Транспорт DNS изменён')
          else error('Узел не подтвердил переключение DNS')
        } catch (e) {
          error(e instanceof ApiError ? e.message : 'Не удалось изменить транспорт DNS')
          await reload()
        } finally {
          setBusy(false)
        }
      },
    })
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
      <div className="min-w-0 flex-1 basis-44">
        <h4 className="text-sm font-medium">DNS через туннель</h4>
        <p className="mt-1 text-xs text-muted-foreground">
          {problem || 'Транспорт DNS основного выхода. Для дополнительных выходов его можно задать отдельно.'}
        </p>
      </div>
      {problem ? (
        <Button variant="outline" size="sm" onClick={() => void reload()}>
          Повторить
        </Button>
      ) : (
        <div className="wp-subnav" role="group" aria-label="Транспорт DNS">
          {(['tcp', 'udp'] as const).map((t) => (
            <button
              key={t}
              type="button"
              disabled={!value || busy || disabled}
              aria-pressed={t === value}
              onClick={() => choose(t)}
            >
              {t.toUpperCase()}
            </button>
          ))}
        </div>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
