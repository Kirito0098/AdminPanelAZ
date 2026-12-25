import { useEffect, useMemo, useState } from 'react'
import { X } from 'lucide-react'
import { getManualCidrEntries } from '@/api/client'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import type { CidrProviderInfo, ManualCidrEntries } from '@/types'

const CUSTOM_PROVIDER_FILENAME = 'custom-ips.txt'

type WizardMode = 'custom' | 'existing'

interface CustomProviderWizardDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  providers: CidrProviderInfo[]
  loading?: boolean
  onSubmit: (payload: {
    providerKey: string
    cidrs_text: string
    asns_text: string
  }) => Promise<void>
  onRemoveEntry: (
    providerKey: string,
    entry: { cidrs?: string[]; asns?: number[] },
  ) => Promise<boolean>
}

const VISIBLE_ENTRIES = 200

/** What the user already added by hand: these entries stay in the pool after every refresh. */
function ManualEntries({
  providerKey,
  disabled,
  onRemoveEntry,
}: {
  providerKey: string
  disabled?: boolean
  onRemoveEntry: CustomProviderWizardDialogProps['onRemoveEntry']
}) {
  const [entries, setEntries] = useState<ManualCidrEntries | null>(null)
  const [failed, setFailed] = useState(false)
  const [removing, setRemoving] = useState(false)

  useEffect(() => {
    let active = true
    setEntries(null)
    setFailed(false)
    getManualCidrEntries(providerKey)
      .then((data) => active && setEntries(data))
      .catch(() => active && setFailed(true))
    return () => {
      active = false
    }
  }, [providerKey])

  if (failed) {
    return <p className="text-xs text-destructive">Не удалось загрузить добавленные ранее записи</p>
  }
  if (!entries) return null

  const rows = [
    ...entries.asns.map((asn) => ({ label: `AS${asn}`, entry: { asns: [asn] } })),
    ...entries.cidrs.map((cidr) => ({ label: cidr, entry: { cidrs: [cidr] } })),
  ]
  if (rows.length === 0) return null

  const remove = async (row: (typeof rows)[number]) => {
    setRemoving(true)
    if (await onRemoveEntry(providerKey, row.entry)) {
      setEntries({
        ...entries,
        cidrs: entries.cidrs.filter((cidr) => cidr !== row.label),
        asns: entries.asns.filter((asn) => `AS${asn}` !== row.label),
      })
    }
    setRemoving(false)
  }

  return (
    <div className="space-y-2">
      <Label>Уже добавлено вручную: {rows.length}</Label>
      <ul className="max-h-40 divide-y overflow-y-auto rounded-md border font-mono text-xs">
        {rows.slice(0, VISIBLE_ENTRIES).map((row) => (
          <li key={row.label} className="flex items-center justify-between gap-2 px-3 py-1">
            {row.label}
            <button
              type="button"
              className="rounded p-1 text-muted-foreground hover:text-destructive"
              aria-label={`Удалить ${row.label}`}
              disabled={disabled || removing}
              onClick={() => void remove(row)}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </li>
        ))}
      </ul>
      {rows.length > VISIBLE_ENTRIES && (
        <p className="text-xs text-muted-foreground">Показаны первые {VISIBLE_ENTRIES}</p>
      )}
    </div>
  )
}

function parseAsnLines(text: string): string[] {
  return text
    .split(/[\n,;\s]+/)
    .map((line) => line.trim())
    .filter(Boolean)
}

export default function CustomProviderWizardDialog({
  open,
  onOpenChange,
  providers,
  loading,
  onSubmit,
  onRemoveEntry,
}: CustomProviderWizardDialogProps) {
  const existingProviders = useMemo(
    () => providers.filter((p) => p.filename !== CUSTOM_PROVIDER_FILENAME),
    [providers],
  )
  const [mode, setMode] = useState<WizardMode>('custom')
  const [providerKey, setProviderKey] = useState(existingProviders[0]?.filename ?? '')
  const [cidrsText, setCidrsText] = useState('')
  const [asnsText, setAsnsText] = useState('')

  useEffect(() => {
    if (!open) return
    setMode('custom')
    setCidrsText('')
    setAsnsText('')
    setProviderKey(existingProviders[0]?.filename ?? '')
  }, [open, existingProviders])

  const cidrCount = useMemo(
    () => cidrsText.split('\n').filter((l) => l.trim() && !l.trim().startsWith('#')).length,
    [cidrsText],
  )
  const asnCount = useMemo(() => parseAsnLines(asnsText).length, [asnsText])

  const resolvedKey = mode === 'custom' ? CUSTOM_PROVIDER_FILENAME : providerKey

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Свои ASN/CIDR"
      description="Записи попадут в SQLite CIDR БД. Затем выполните сборку (этап 2) и развёртывание — и включите провайдера на вкладке «Провайдеры»."
      confirmLabel="Добавить в БД"
      loading={loading}
      onConfirm={async () => {
        if (!resolvedKey) return
        await onSubmit({
          providerKey: resolvedKey,
          cidrs_text: cidrsText,
          asns_text: asnsText,
        })
        setCidrsText('')
        setAsnsText('')
      }}
    >
      <div className="space-y-4 py-2">
        <div className="space-y-2">
          <Label>Куда добавить</Label>
          <div className="grid gap-2 sm:grid-cols-2">
            <button
              type="button"
              disabled={loading}
              onClick={() => setMode('custom')}
              className={cn(
                'rounded-lg border px-3 py-2.5 text-left transition-colors',
                mode === 'custom'
                  ? 'border-primary bg-primary/10 ring-1 ring-primary'
                  : 'hover:bg-muted/40',
              )}
            >
              <div className="text-sm font-medium">Свой список</div>
              <div className="mt-0.5 text-xs text-muted-foreground">
                Отдельный провайдер «Свой список» ({CUSTOM_PROVIDER_FILENAME})
              </div>
            </button>
            <button
              type="button"
              disabled={loading || existingProviders.length === 0}
              onClick={() => setMode('existing')}
              className={cn(
                'rounded-lg border px-3 py-2.5 text-left transition-colors',
                mode === 'existing'
                  ? 'border-primary bg-primary/10 ring-1 ring-primary'
                  : 'hover:bg-muted/40',
                existingProviders.length === 0 && 'opacity-50',
              )}
            >
              <div className="text-sm font-medium">Дописать к провайдеру</div>
              <div className="mt-0.5 text-xs text-muted-foreground">
                Добавить CIDR/ASN в Akamai, Cloudflare и т.д.
              </div>
            </button>
          </div>
        </div>

        {mode === 'existing' && (
          <div className="space-y-2">
            <Label htmlFor="custom-provider-key">Провайдер</Label>
            <select
              id="custom-provider-key"
              className="flex h-9 w-full rounded-md border bg-background px-3 text-sm"
              value={providerKey}
              onChange={(e) => setProviderKey(e.target.value)}
              disabled={loading}
            >
              {existingProviders.map((p) => (
                <option key={p.filename} value={p.filename}>
                  {p.name} ({p.filename})
                </option>
              ))}
            </select>
          </div>
        )}

        {open && resolvedKey && (
          <ManualEntries providerKey={resolvedKey} disabled={loading} onRemoveEntry={onRemoveEntry} />
        )}

        <div className="space-y-2">
          <Label htmlFor="custom-cidrs">CIDR (по одному на строку)</Label>
          <Textarea
            id="custom-cidrs"
            rows={5}
            placeholder={'203.0.113.0/24\n198.51.100.0/24'}
            value={cidrsText}
            onChange={(e) => setCidrsText(e.target.value)}
            disabled={loading}
            className="font-mono text-xs"
          />
          <p className="text-xs text-muted-foreground">Строк: {cidrCount}</p>
        </div>

        <div className="space-y-2">
          <Label htmlFor="custom-asns">ASN (AS12345 или 12345)</Label>
          <Textarea
            id="custom-asns"
            rows={3}
            placeholder={'AS13335\nAS15169'}
            value={asnsText}
            onChange={(e) => setAsnsText(e.target.value)}
            disabled={loading}
            className="font-mono text-xs"
          />
          <p className="text-xs text-muted-foreground">ASN: {asnCount}</p>
        </div>
      </div>
    </ConfirmDialog>
  )
}
