import type { ReactNode } from 'react'

/** Строку таблицы раскрывает клик мышью, эта кнопка в первой ячейке — клавиатура. */
export default function RowToggle({
  open,
  onToggle,
  children,
}: {
  /** Не задан — кнопка не раскрывает строку, а ведёт дальше. */
  open?: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      className="min-w-0 max-w-full truncate rounded-sm text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      onClick={(event) => {
        event.stopPropagation()
        onToggle()
      }}
    >
      {children}
    </button>
  )
}
