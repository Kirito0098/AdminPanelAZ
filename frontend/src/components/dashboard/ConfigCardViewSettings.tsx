import { useFeatureModules } from '@/context/FeatureModulesContext'
import { Pipette, SlidersHorizontal } from 'lucide-react'
import { useRef } from 'react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Input } from '@/components/ui/input'
import {
  ACCENT_OPTIONS,
  DEFAULT_CONFIG_CARD_VIEW_PREFS,
  DEFAULT_CUSTOM_BUTTON_COLOR,
  FIELD_LABELS,
  GRID_COLS_OPTIONS,
  isValidHexColor,
  normalizeHexColor,
  type CardButtonAccent,
  type CardGridCols,
  type ConfigCardFieldVisibility,
  type ConfigCardViewPrefs,
} from '@/lib/configCardViewPrefs'
import { cn } from '@/lib/utils'

interface ConfigCardViewSettingsProps {
  prefs: ConfigCardViewPrefs
  onChange: (prefs: ConfigCardViewPrefs) => void
}

const FIELD_KEYS = Object.keys(
  DEFAULT_CONFIG_CARD_VIEW_PREFS.fields,
) as (keyof ConfigCardFieldVisibility)[]

export default function ConfigCardViewSettings({ prefs, onChange }: ConfigCardViewSettingsProps) {
  const { isEnabled } = useFeatureModules()
  const downloadsEnabled = isEnabled('qr_downloads')
  const visibleFields = FIELD_KEYS.filter((key) => {
    if (key === 'downloadButtons') return downloadsEnabled
    if (key === 'trafficLink') return isEnabled('traffic_sync')
    return true
  })
  const colorInputRef = useRef<HTMLInputElement>(null)
  const customColor = normalizeHexColor(prefs.customButtonColor) ?? DEFAULT_CUSTOM_BUTTON_COLOR

  const setGridCols = (gridCols: CardGridCols) => {
    onChange({ ...prefs, gridCols })
  }

  const setButtonAccent = (buttonAccent: CardButtonAccent) => {
    onChange({ ...prefs, buttonAccent })
  }

  const setCustomColor = (value: string) => {
    const normalized = normalizeHexColor(value)
    if (!normalized) return
    onChange({
      ...prefs,
      buttonAccent: 'custom',
      customButtonColor: normalized,
    })
  }

  const toggleField = (key: keyof ConfigCardFieldVisibility, checked: boolean) => {
    onChange({
      ...prefs,
      fields: { ...prefs.fields, [key]: checked },
    })
  }

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="icon"
          className="h-10 w-10 shrink-0 text-muted-foreground max-md:h-11 max-md:w-11"
          aria-label="Настройки карточек"
          title="Настройки карточек"
        >
          <SlidersHorizontal size={16} />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" aria-label="Настройки карточек" className="rx-settings w-72 p-3">
        <div className="rx-heading">
          <SlidersHorizontal size={17} aria-hidden />
          Настройки карточек
          <button type="button" onClick={() => onChange(DEFAULT_CONFIG_CARD_VIEW_PREFS)}>
            Сбросить
          </button>
        </div>
        <p className="pb-1.5 text-xs font-medium text-muted-foreground">
          Столбцы
        </p>
        <div className="mb-3 flex flex-wrap items-center gap-1 rounded-xl border bg-muted/30 p-1">
          {GRID_COLS_OPTIONS.map((option) => (
            <Button
              key={option.value}
              type="button"
              size="sm"
              aria-pressed={prefs.gridCols === option.value}
              variant={prefs.gridCols === option.value ? 'default' : 'ghost'}
              className="h-7 flex-1 px-2 text-xs"
              onClick={() => setGridCols(option.value)}
            >
              {option.label}
            </Button>
          ))}
        </div>

        <div className="my-2 h-px bg-border" />

        <p className="pb-1.5 text-xs font-medium text-muted-foreground">
          Показывать
        </p>
        <div className="rx-visibility">
          {visibleFields.map((key) => (
            <label
              key={key}
              className="flex cursor-pointer items-center gap-2 text-xs leading-none"
            >
              <Checkbox
                checked={prefs.fields[key]}
                onCheckedChange={(checked) => toggleField(key, checked === true)}
              />
              <span>{FIELD_LABELS[key]}</span>
            </label>
          ))}
        </div>

        <div className="my-2 h-px bg-border" />

        <p className="pb-1.5 text-xs font-medium text-muted-foreground">
          {downloadsEnabled ? 'Цвет кнопок' : 'Цвет меток профиля'}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {ACCENT_OPTIONS.map((option) => {
            const active = prefs.buttonAccent === option.value
            return (
              <button
                key={option.value}
                type="button"
                title={option.label}
                aria-label={option.label}
                aria-pressed={active}
                onClick={() => setButtonAccent(option.value)}
                className={cn(
                  'flex h-8 w-8 items-center justify-center rounded-md border-2 transition-all',
                  active ? 'border-primary ring-2 ring-primary/30' : 'border-transparent hover:border-muted-foreground/30',
                )}
              >
                <span className={cn('h-5 w-5 rounded-sm border', option.swatchClass)} />
              </button>
            )
          })}
          <button
            type="button"
            title="Свой цвет"
            aria-label="Свой цвет"
            aria-pressed={prefs.buttonAccent === 'custom'}
            onClick={() => {
              setButtonAccent('custom')
              colorInputRef.current?.click()
            }}
            className={cn(
              'relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-md border-2 transition-all',
              prefs.buttonAccent === 'custom'
                ? 'border-primary ring-2 ring-primary/30'
                : 'border-transparent hover:border-muted-foreground/30',
            )}
          >
            <span
              className="h-5 w-5 rounded-sm border border-white/20"
              style={{ backgroundColor: customColor }}
            />
            <Pipette size={10} className="absolute bottom-0.5 right-0.5 text-white drop-shadow" />
          </button>
          <input
            ref={colorInputRef}
            type="color"
            value={customColor}
            onChange={(e) => setCustomColor(e.target.value)}
            className="sr-only"
            tabIndex={-1}
            aria-hidden
          />
        </div>
        {prefs.buttonAccent === 'custom' && (
          <div className="mt-2 flex items-center gap-2">
            <label className="relative h-8 w-8 shrink-0 cursor-pointer overflow-hidden rounded-md border">
              <span
                className="block h-full w-full"
                style={{ backgroundColor: customColor }}
              />
              <input
                type="color"
                value={customColor}
                onChange={(e) => setCustomColor(e.target.value)}
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                aria-label="Выбрать цвет"
              />
            </label>
            <Input
              value={prefs.customButtonColor}
              onChange={(e) => {
                const next = e.target.value
                onChange({ ...prefs, buttonAccent: 'custom', customButtonColor: next })
              }}
              onBlur={() => {
                if (!isValidHexColor(prefs.customButtonColor)) {
                  onChange({ ...prefs, customButtonColor: customColor })
                } else {
                  setCustomColor(prefs.customButtonColor)
                }
              }}
              placeholder="#00bcd4"
              className="h-8 font-mono text-xs"
              spellCheck={false}
            />
          </div>
        )}
        <p className="mt-2 text-[10px] leading-snug text-muted-foreground">
          {downloadsEnabled ? 'Цвет применяется к кнопке «Подключить».' : 'Цвет применяется к меткам AntiZapret и VPN.'}
        </p>
      </PopoverContent>
    </Popover>
  )
}
