# UI PRIMITIVES (components/ui)

Hand-written shadcn-style layer (a `components.json` exists, but primitives are maintained in-tree, not CLI-generated). Radix `@radix-ui/react-*` + `cva` variants + `cn()` from `@/lib/utils`. Named exports, mostly trailing `export { X }`.

## FILE NAMING (mixed by design)
- kebab-case for Radix-derived primitives: `dropdown-menu.tsx`, `percent-bar.tsx`, `protocol-badge.tsx`.
- PascalCase for app-level components: `ProgressBar.tsx`, `DatePickerField.tsx`. Match the existing file's case; do NOT normalize.

## FAN-IN (treat as API)
`button` 134, `badge` 100, `input` 66, `label` 65, `card` 47, `Spinner` 45, `select` 34, `EmptyState` 26, `switch` 23, `ProgressBar` 22, `dialog` 17, `table` 16. Changes to Button/Badge variants touch dozens of screens.

## CONVENTIONS
- Extended beyond stock shadcn: `Badge` gains `success`/`warning` variants + borderless pill; `Button` icon variant is 44px mobile tap target (`h-9 w-9 max-md:min-h-[44px] max-md:min-w-[44px] touch-manipulation`).
- THREE progress systems coexist — pick by surface: `progress.tsx` (Radix-like), `ProgressBar.tsx` (`AppProgress`, `GlobalProgressBar`, `InlineProgressBar` — app-level), `percent-bar.tsx` (SVG, CSP-safe, no inline style). Never build progress with `<div style={{width}}>`.
- CSP: avoid inline `style` for dynamic visual values; SVG geometry or utility classes. Only sanctioned `style=`: `DatePickerField` portal positioning.
- `ui/dialog.tsx` special-cases the date picker (`[data-datepicker-portal]` stops Radix closing on calendar clicks; `DatePickerField` needs `pointer-events-auto` because Radix sets `pointer-events:none` on body).
- Mobile/Telegram-mini first-class: `max-md:` sizing, `dvh` heights, `touch-manipulation`, compact tabs class `orientation-compact-tabs-trigger`.
- Accessibility: every interactive control carries `aria-label`/`aria-pressed` and explicit `type="button"`.

## INVENTORY NOTES
- All user-facing copy is Russian, hard-coded in JSX; `aria-label` strings are Russian too.
- `Toast`, `avatar`, `calendar`, `progress`, `sheet` have ~1–2 consumers each — check for a live consumer before extending them.
- `percent-bar.tsx` exports both a default and a free `PercentBar` forwarding ref.
- `Sheet` is exported whole; its sub-pieces are not re-exported.
- Default exports: `Spinner`, `Toast`, `EmptyState`, `BackgroundTaskProgress`, `DatePickerField`; everything else is named exports.

## ANTI-PATTERNS
- Do not build new application dialogs on raw `@/components/ui/dialog` — use `@/components/shared/AppDialog` (sm/md/lg/xl, dvh max-heights). Raw Dialog only inside `ui/` and AppDialog itself.
- No `eslint-disable`/`@ts-ignore`/`as any` (the only suppression in 52 files is one justified line in `calendar.tsx:102`).
- No test coverage here; the nearest UI test is `notifications/NotificationCard.test.tsx` — verify via typecheck/lint.
