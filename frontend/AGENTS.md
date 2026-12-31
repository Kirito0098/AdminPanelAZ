# FRONTEND KNOWLEDGE BASE

**Generated:** 2026-12-12
**Commit:** f7acd28b
**Branch:** release/2.27.2

## Дизайн Relay

Для редизайна AdminPanelAZ основной источник визуальных решений — [карта дизайна Relay](demo/Relay-map.html). Перед изменениями открой «Правила Relay», проверки и примеры нужного раздела. Если демо расходится с картой, следуй карте. Согласованные с пользователем изменения дизайна фиксируй в карте.

Перед коммитом сверяй изменённые экраны и диалоги с картой на свежей сборке Relay.html в обеих темах на телефоне и компьютере. Обновляй затронутые примеры по результатам проверки.

## Готовность дизайна Relay

Дизайн раздела готов, когда он соответствует карте Relay, интерфейс охватывает все существующие функции, сценарии работают на тестовых данных, обе темы проверены на телефоне и компьютере, а карты дизайна и технических доработок актуальны.

Серверную реализацию и проверки на стенде ведём отдельно в Relay-tech.html. Отсутствие реальных файловых операций, шифрования или отправки в Telegram не блокирует готовность дизайна. В отчётах о редизайне не перечисляй штатные ограничения демо. Если раздел ещё в работе, укажи конкретную недоработку интерфейса или непроверенный сценарий.

## OVERVIEW
React 18 + TypeScript + Vite panel for the AdminPanelAZ VPN backend; one Vite config produces two bundles: the admin panel (`index.html` → `src/main.tsx`) and the Telegram Mini App (`tg-mini.html` → `src/tg-mini/main.tsx`, mode `tg-mini`).

## STRUCTURE
```
frontend/
├── index.html / tg-mini.html   # two entry HTML files (CSP nonce placeholder)
├── vite.config.ts              # BOTH build modes: CSP nonce, base './', tg-mini mode, dev proxy
├── scripts/                    # build gates: check-entry-chunks.mjs, swap-build.mjs (atomic swap)
└── src/
    ├── main.tsx / App.tsx / AppShell.tsx   # bootstrap, routes, post-login shell (all lazy)
    ├── types.ts                # ~240 exported types; the global backend contract hub
    ├── api/                    # typed client layer; AGENTS.md inside
    ├── components/             # feature components; AGENTS.md inside
    ├── pages/                  # route pages; AGENTS.md inside
    ├── tg-mini/                # Telegram Mini App; AGENTS.md inside
    ├── lib/                    # pure helpers; AGENTS.md inside
    ├── context/                # app-wide providers: useAuth, useNode, useNotifications (202 refs), useProgress, useFeatureModules, useTheme, useTimezone
    ├── hooks/                  # shared hooks: useLatestRequest, useConfirmDialog, useHaReplicaReadonly, useBackgroundTaskPoll, useIntervalWhenVisible
    └── styles/index.css        # Tailwind entry + theme tokens; only source of .chart-responsive[data-h] and .monitoring-slice-dot-* rules
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Add an endpoint | `src/api/<domain>.ts` | one function per endpoint, thin `apiFetch` wrapper; re-export in `src/api/client.ts` |
| Add a page | `src/pages/` | wire lazy route in `AppShell.tsx`, NOT in `App.tsx` |
| Add a feature toggle gate | `AppShell.tsx` `FeatureGuardRoute` | single place; pages must not duplicate |
| Change shared UI text/labels | `src/lib/uiLabels.ts` and per-domain `*Labels.ts` | no i18n layer, copy is Russian |
| Change build policy | `vite.config.ts` + `scripts/check-entry-chunks.mjs` | both affect backend asset serving |
| Change a provider contract | `src/context/` | useAuth/useNode/useNotifications ripple across all pages |

## CONVENTIONS
- Only deviations from stock stack are listed here; per-directory detail in child AGENTS.md files.
- Path alias `@` → `src`. Strict TS (`noUnusedLocals`, `noUnusedParameters`). ESLint flat config only — no Prettier/biome.
- All user-facing copy is inline Russian; code comments mix Russian/English. Server fields stay snake_case.
- Errors always narrowed: `err instanceof ApiError ? err.message : '<Russian fallback>'`, surfaced via `useNotifications()`.
- UI primitives are hand-written shadcn-style under `src/components/ui/` (there IS a `components.json`); compose classes with `cn()` from `@/lib/utils`.
- CSP forbids inline `style` for dynamic visual values; charts go through `ChartResponsive` (ResizeObserver render prop), progress via SVG/geometry.
- HA replicas are read-only in UI: `useHaReplicaReadonly()` + `HaReplicaBanner`; node-scoped loads drop stale responses via `createLatestRequest`.

## ANTI-PATTERNS (THIS PROJECT)
- NEVER build into the served directory: `vite build --outDir dist.next` then `scripts/swap-build.mjs` (atomic, with rollback).
- NEVER hardcode a CSP nonce; `%CSP_NONCE%` is a build-time placeholder the backend substitutes.
- Entry bundle must stay neutral for anonymous visitors: no recharts, no VPN stop words (antizapret/openvpn/vpn/wireguard/amnezia/awg/warp/xray/proxy/tunnel); `check:bundle` fails the build, and `build`/`build:tg-mini` run the gate on the `*.next` directory before the swap.
- Mini App entry is public before Telegram sign-in and must stay neutral: only the shell/navigation are bundled there, every screen is lazy, and `check:bundle:tg-mini` fails on any VPN stop word (no allowlist, audit FE-46).
- Never send the access token in an SSE URL; use `getStreamTicket` (`src/api/streamTicket.ts`).
- Access JWT lives in memory only (`lib/accessToken.ts`); never persist to localStorage.
- Do not create a second `NotificationBell`/SSE source; do not duplicate a page that already exists.
- Do not treat node-agent auth failures (`code: 'node_auth'`, `X-Node-Key`) as expired panel sessions; `http.ts` keeps the session.
- `tg-mini-move-script-to-body` is load-bearing for ACCESS_PATH; keep the tg-mini entry script before `</body>`.

## COMMANDS
```bash
# from frontend/, Node >= 22
npm run dev            # Vite :5173, proxies /api -> 127.0.0.1:8000 (X-Forwarded-Proto: https); VITE_DEV_BACKEND_PORT overrides the port for installs with another BACKEND_PORT
npm run dev:tg-mini    # Mini App mode, /tg-mini.html
npm run typecheck      # tsc --noEmit  (primary correctness gate)
npm run lint           # eslint . --quiet
npm test               # vitest run; env node by default, jsdom via // @vitest-environment jsdom per file
npm run build          # vite -> dist.next, bundle gate on dist.next, then swap into the SERVED dist/ - NOT on this live host
npm run build:tg-mini  # vite -> ../backend/app/static/tg_mini.next, gate --mini-app, swap last - NOT on this live host
npm run check:bundle:tg-mini  # Mini App entry gate over the served tg_mini build
npx vite build --outDir /tmp/az-build/dist --emptyOutDir && node scripts/check-entry-chunks.mjs /tmp/az-build/dist   # safe build + bundle gate here
```

## NOTES
- This is the live production server: never run build/swap/deploy scripts casually; typecheck/lint/vitest are the safe verification set.
- Test files are colocated `*.test.ts(x)`; most coverage is in `src/api`, `src/lib`, `src/tg-mini` — pages and most components have no unit tests, they are guarded by typecheck/lint/build. Add a page test only for logic (filters, periods, calculations, permissions, request params), never for rendered wording or markup; append to the page's existing test file instead of new `*.audit.test.tsx` files.
