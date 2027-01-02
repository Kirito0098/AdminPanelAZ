export default function PanelBrand({ label = "Панель" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <svg viewBox="0 0 58 45" className="w-8 shrink-0 text-primary" aria-hidden>
        <path fill="currentColor" d="M0 42 21 3h12L12 42Zm18 0L39 3h16L49 14h-5L29 42Zm17 0 6-11h16l-6 11Z" />
      </svg>
      <span className="text-xl font-semibold leading-none tracking-tighter">{label}</span>
    </div>
  )
}
