import { useMemo, useState } from 'react'
import { Calendar as CalendarIcon } from 'lucide-react'
import { Calendar } from '@/components/ui/calendar'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { formatLocalDate, parseLocalDate } from '@/lib/trafficPeriod'
import { cn } from '@/lib/utils'

function formatDisplayDate(iso: string): string {
  const parsed = parseLocalDate(iso)
  if (!parsed) return ''
  const dd = String(parsed.getDate()).padStart(2, '0')
  const mm = String(parsed.getMonth() + 1).padStart(2, '0')
  return `${dd}.${mm}.${parsed.getFullYear()}`
}

type DatePickerFieldProps = {
  id?: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
  /** Allow clearing the value from the calendar footer. */
  allowClear?: boolean
  fromDate?: Date
}

/** Themed single-date picker (YYYY-MM-DD value) — avoids native light OS calendars. */
export default function DatePickerField({
  id,
  value,
  onChange,
  disabled = false,
  allowClear = true,
  fromDate,
}: DatePickerFieldProps) {
  const [open, setOpen] = useState(false)
  const selected = useMemo(() => (value ? parseLocalDate(value) ?? undefined : undefined), [value])
  const display = value ? formatDisplayDate(value) : ''

  const choose = (next: string) => {
    onChange(next)
    setOpen(false)
  }

  return (
    <Popover modal open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          id={id}
          type="button"
          disabled={disabled}
          className={cn(
            'flex h-11 w-full items-center justify-between gap-2 rounded-md border border-input bg-background px-3 py-2 text-left text-sm ring-offset-background',
            'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2',
            'disabled:cursor-not-allowed disabled:opacity-50',
            'lg:text-base xl:h-12',
            !display && 'text-muted-foreground',
          )}
        >
          <span className="min-w-0 truncate">{display || 'ДД.ММ.ГГГГ'}</span>
          <CalendarIcon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        aria-label="Выбор даты"
        className="w-[300px] p-2"
        onOpenAutoFocus={(event) => {
          const day = (event.currentTarget as HTMLElement).querySelector<HTMLElement>('[data-calendar-focus]')
          if (!day) return
          event.preventDefault()
          day.focus()
        }}
      >
        <Calendar
          mode="single"
          selected={selected}
          fromDate={fromDate}
          onSelect={(date) => {
            if (date) choose(formatLocalDate(date))
          }}
        />
        <div className="mt-1 flex items-center justify-between gap-2 border-t px-1 pt-2">
          {allowClear ? (
            <Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs" onClick={() => choose('')}>
              Очистить
            </Button>
          ) : (
            <span />
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 px-2 text-xs"
            onClick={() => choose(formatLocalDate(new Date()))}
          >
            Сегодня
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
