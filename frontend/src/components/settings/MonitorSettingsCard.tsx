import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Cpu, Gauge, MemoryStick, Save } from 'lucide-react'
import { ApiError, getMonitorSettings, updateMonitorSettings } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from '@/components/settings/SettingsCard'
import { SettingsMetaLine } from '@/components/settings/SettingsChrome'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import { LABEL_COOLDOWN_MIN } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import type { MonitorSettings } from '@/types'

const CPU_PRESETS = [70, 80, 90, 95] as const
const RAM_PRESETS = [70, 80, 90, 95] as const
const INTERVAL_PRESETS = [30, 60, 120, 300] as const
const COOLDOWN_PRESETS = [15, 30, 60, 120] as const
const SUSTAINED_PRESETS = [0, 60, 180, 300, 600] as const

function formatInterval(seconds: number) {
  if (seconds < 60) return `${seconds} сек`
  if (seconds % 60 === 0) return `${seconds / 60} мин`
  return `${seconds} сек`
}

function formatSustained(seconds: number) {
  if (seconds === 0) return 'Сразу'
  return formatInterval(seconds)
}

function PresetButtons({
  values,
  selected,
  onSelect,
  label,
  format = (v: number) => String(v),
}: {
  values: readonly number[]
  selected: number
  onSelect: (value: number) => void
  label: string
  format?: (value: number) => string
}) {
  return (
    <fieldset aria-label={label} className="flex min-w-0 flex-wrap gap-2 border-0 p-0">
      {values.map((value) => (
        <button
          key={value}
          type="button"
          aria-pressed={selected === value}
          onClick={() => onSelect(value)}
          className={cn(
            'rounded-lg border px-3 py-1.5 text-sm font-medium transition-all',
            selected === value
              ? 'border-primary/40 bg-primary/5 text-primary ring-1 ring-primary/20'
              : 'hover:border-muted-foreground/30 hover:bg-muted/50',
          )}
        >
          {format(value)}
        </button>
      ))}
    </fieldset>
  )
}

function ThresholdField({
  id,
  icon: Icon,
  label,
  hint,
  value,
  presets,
  onChange,
}: {
  id: string
  icon: LucideIcon
  label: string
  hint: string
  value: number
  presets: readonly number[]
  onChange: (value: number) => void
}) {
  return (
    <div className="space-y-3 rounded-lg border bg-muted/15 p-4">
      <div className="flex items-center gap-2">
        <Icon size={16} className="text-muted-foreground" />
        <Label htmlFor={id} className="font-medium">
          {label}
        </Label>
      </div>
      <PresetButtons
        values={presets}
        selected={value}
        onSelect={onChange}
        label={`Пресеты: ${label}`}
        format={(v) => `${v}%`}
      />
      <div className="flex items-center gap-2">
        <Input
          id={id}
          type="number"
          min={1}
          max={100}
          className="h-9 w-20"
          value={value}
          onChange={(e) => onChange(Number(e.target.value))}
        />
        <span className="text-xs text-muted-foreground">%</span>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">{hint}</p>
    </div>
  )
}

export default function MonitorSettingsCard() {
  const { success, error: notifyError } = useNotifications()
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState<MonitorSettings | null>(null)
  const [cpu, setCpu] = useState(90)
  const [ram, setRam] = useState(90)
  const [intervalSec, setIntervalSec] = useState(60)
  const [cooldownMin, setCooldownMin] = useState(30)
  const [sustainedSec, setSustainedSec] = useState(180)

  const load = useCallback(() => {
    setLoading(true)
    setLoadError(null)
    getMonitorSettings()
      .then((data) => {
        setSaved(data)
        setCpu(data.cpu_threshold)
        setRam(data.ram_threshold)
        setIntervalSec(data.interval_seconds)
        setCooldownMin(data.cooldown_minutes)
        setSustainedSec(data.sustained_seconds)
      })
      .catch((err) => {
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки мониторинга'
        setLoadError(message)
        notifyError(message)
      })
      .finally(() => setLoading(false))
  }, [notifyError])

  useEffect(() => {
    void load()
  }, [load])

  const isDirty = useMemo(() => {
    if (!saved) return false
    return (
      saved.cpu_threshold !== cpu ||
      saved.ram_threshold !== ram ||
      saved.interval_seconds !== intervalSec ||
      saved.cooldown_minutes !== cooldownMin ||
      saved.sustained_seconds !== sustainedSec
    )
  }, [saved, cpu, ram, intervalSec, cooldownMin, sustainedSec])

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!saved) return
    setSaving(true)
    try {
      const updated = await updateMonitorSettings({
        cpu_threshold: cpu,
        ram_threshold: ram,
        interval_seconds: intervalSec,
        cooldown_minutes: cooldownMin,
        sustained_seconds: sustainedSec,
      })
      setSaved(updated)
      setCpu(updated.cpu_threshold)
      setRam(updated.ram_threshold)
      setIntervalSec(updated.interval_seconds)
      setCooldownMin(updated.cooldown_minutes)
      setSustainedSec(updated.sustained_seconds)
      success('Настройки мониторинга сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <Spinner label="Загрузка настроек мониторинга..." className="py-12" />
  }

  // Не подставляем дефолты вместо незагруженных настроек: сохранить их нельзя.
  if (!saved) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить настройки мониторинга">
          {loadError ?? 'Настройки не загружены'}
        </SettingsAlert>
        <Button type="button" variant="outline" size="sm" onClick={load}>
          Повторить
        </Button>
      </div>
    )
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Gauge size={16} aria-hidden />
          </span>
          <div className="min-w-0">
            <CardTitle>Нагрузка на сервер</CardTitle>
            <CardDescription className="mt-1">
              Панель следит за CPU и RAM и шлёт предупреждение в Telegram, если нагрузка долго выше порога
            </CardDescription>
            <div className="mt-2 text-xs text-muted-foreground">
              <SettingsMetaLine
                items={[
                  { label: 'порог CPU', value: `${cpu}%` },
                  { label: 'порог RAM', value: `${ram}%` },
                  { label: 'проверка', value: formatInterval(intervalSec) },
                  { label: 'удержание', value: formatSustained(sustainedSec) },
                ]}
              />
            </div>
          </div>
        </div>
      </CardHeader>
      <CardContent>
        <InlineProgressBar active={saving} label="Сохранение настроек..." />
        <form onSubmit={handleSubmit} className="space-y-5">
          <div className="grid gap-4 md:grid-cols-2">
            <ThresholdField
              id="monitor-cpu"
              icon={Cpu}
              label="Процессор (CPU)"
              hint="Уведомление, если загрузка процессора держится выше порога"
              value={cpu}
              presets={CPU_PRESETS}
              onChange={setCpu}
            />
            <ThresholdField
              id="monitor-ram"
              icon={MemoryStick}
              label="Память (RAM)"
              hint="Уведомление, если занятой памяти больше указанного процента"
              value={ram}
              presets={RAM_PRESETS}
              onChange={setRam}
            />
          </div>

          <div className="grid grid-cols-1 gap-4 rounded-lg border bg-muted/10 p-4 sm:grid-cols-2 lg:grid-cols-3">
            <div className="space-y-3">
              <Label htmlFor="monitor-interval" className="text-xs text-muted-foreground">
                Как часто проверять
              </Label>
              <PresetButtons
                values={INTERVAL_PRESETS}
                selected={intervalSec}
                onSelect={setIntervalSec}
                label="Пресеты: как часто проверять"
                format={formatInterval}
              />
              <div className="flex items-center gap-2">
                <Input
                  id="monitor-interval"
                  type="number"
                  min={10}
                  max={3600}
                  aria-label="Как часто проверять, сек"
                  className="h-9 w-24"
                  value={intervalSec}
                  onChange={(e) => setIntervalSec(Number(e.target.value))}
                />
                <span className="text-xs text-muted-foreground">сек</span>
              </div>
            </div>

            <div className="space-y-3">
              <Label htmlFor="monitor-cooldown" className="text-xs text-muted-foreground">
                {LABEL_COOLDOWN_MIN}
              </Label>
              <PresetButtons
                values={COOLDOWN_PRESETS}
                selected={cooldownMin}
                onSelect={setCooldownMin}
                label={`Пресеты: ${LABEL_COOLDOWN_MIN}`}
                format={(v) => `${v} мин`}
              />
              <div className="flex items-center gap-2">
                <Input
                  id="monitor-cooldown"
                  type="number"
                  min={1}
                  max={1440}
                  aria-label={LABEL_COOLDOWN_MIN}
                  className="h-9 w-20"
                  value={cooldownMin}
                  onChange={(e) => setCooldownMin(Number(e.target.value))}
                />
                <span className="text-xs text-muted-foreground">мин</span>
              </div>
            </div>

            <div className="space-y-3">
              <Label htmlFor="monitor-sustained" className="text-xs text-muted-foreground">
                Длительность высокой нагрузки
              </Label>
              <PresetButtons
                values={SUSTAINED_PRESETS}
                selected={sustainedSec}
                onSelect={setSustainedSec}
                label="Пресеты: длительность высокой нагрузки"
                format={formatSustained}
              />
              <div className="flex items-center gap-2">
                <Input
                  id="monitor-sustained"
                  type="number"
                  min={0}
                  max={3600}
                  aria-label="Длительность высокой нагрузки, сек"
                  className="h-9 w-24"
                  value={sustainedSec}
                  onChange={(e) => setSustainedSec(Number(e.target.value))}
                />
                <span className="text-xs text-muted-foreground">сек</span>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                {sustainedSec === 0
                  ? '0 — сразу после превышения, без ожидания.'
                  : sustainedSec < intervalSec
                    ? `Окно не может быть короче интервала проверки: удержание считается не менее ${formatInterval(intervalSec)}.`
                    : `Несколько замеров подряд в течение ${formatSustained(sustainedSec)}.`}
              </p>
            </div>
          </div>

          <SettingsAlert variant="info" title="Как это работает">
            Сначала нагрузка должна превысить порог и удержаться заданное время. Повторные сообщения не чаще, чем
            раз в {cooldownMin} мин.
          </SettingsAlert>

          <div className="flex justify-end border-t pt-4">
            <Button type="submit" disabled={saving || !isDirty} className="gap-1.5">
              <Save size={16} />
              {saving ? 'Сохранение...' : 'Сохранить'}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
