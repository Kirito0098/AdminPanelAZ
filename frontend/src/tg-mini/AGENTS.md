# TELEGRAM MINI APP (src/tg-mini)

Second bundle of the same Vite config (`--mode tg-mini`, `tg-mini.html` → `main.tsx`). HashRouter (`App.tsx`), entry-script moved before `</body>` (`tg-mini-move-script-to-body` — load-bearing for `window.__PANEL_ACCESS_PATH__`, read at module-eval time). Output: ES chunks into `backend/app/static/tg_mini`, no manifest/cssCodeSplit/modulePreload.

## WHERE TO LOOK
| Task | Location |
|------|----------|
| HTTP calls | `api.ts` — ~37 request functions + `getTgToken/clearTgToken/refreshTgSessionFromInitData`; routes through shared `@/api/http` (`apiFetchAtBase`, `setApiTransport`); 13 importers |
| Auth/feature flags | `context/TgAuthContext.tsx` — `useTgAuth` (14 files): `{status, error, settings, features, featuresReady, isAdmin, retryAuth, refreshSettings, refreshFeatures}` |
| Route guards | `AdminGate.tsx` (admin-only routes), `FeatureGate.tsx` |
| Pages | `pages/` — every screen is lazy via `lazyWithRetry` (entry stays neutral for anonymous visitors): `Configs` dispatches `AdminConfigs` (lazy) vs `UserConfigs` by role, plus `AccessRequests`, `Clients`, `Messages`, `Settings`, `UnlockCodes` |
| Shared mini UI | `components/` — `MiniPageHeader` (8 importers; contract: `onRefresh`, `refreshing`, `title`, `subtitle`), `MiniListToolbar`, `MiniBottomNav`, `ConfigManagePanel` 540, `CreateConfigDialog` 514, `PortalLinkCard` |
| Pure helpers | `lib/` — `telegramInitData`, `telegramWebAppInit` (idempotent: `main.tsx` and the provider both call it), `startParam`, `profileFiles`, `vpnVisibility`, `shareDownloadLink`, `platformMeta`, `localDate`, `clientStatus`, `trafficLimit`, `messageLimits`, `limitsFeedback`, `subtitles` |
| Styles | `styles/tg-mini.css` (one global file, 152 selectors, `hsl(var(--token))` on app theme vars, safe-area vars `--tg-mini-safe-*`, `.is-*` state classes) |

## CONVENTIONS
- Data fetching inside pages: `load(options?: { silent?: boolean })` wrapped in `useCallback`, local `useState`, `Promise.all`, `finally` — no react-query/SWR.
- Errors: `err instanceof ApiError ? err.message : '<Russian fallback>'`; NO toast system — inline feedback (`text-destructive`, `tg-mini-feedback`, `tg-mini-inline-alert`).
- Node-scoped writes carry `X-Expected-Node-Id` of the node the Mini App shows (`getTgNodes`/`activateTgNode` → `setTgExpectedNodeId`; transport applies it on non-GET for both panel bases). A node switched elsewhere answers `409 active_node_changed`: the server text is shown as-is and `MiniNodeSelector` reloads the node list + page — never adopt the new node silently.
- Role split happens in-page (`Configs`, `Messages` branch on `useTgAuth().isAdmin`); admin routes additionally wrapped in `AdminGate`.
- Protocol/feature gates are mandatory before rendering protocol UI: `featureEnabledProtocols(features)`, `isVpnTypeVisibleInPolicy(type, settings.visible_vpn_profiles, isAdmin)`, `protocolFiltersForPolicy`, `selectablePlanNodes(nodes)`; check `featuresReady` first.
- Telegram WebApp APIs called directly: haptics `notificationOccurred('success')` after save/copy/create.
- Tests: `AdminGate.test.tsx`, `api.test.ts`, `lib/*.test.ts` (limits, statuses, subtitles, platform, Telegram init), component/page tests for `ConfigActionDialog`, `CreateConfigDialog`, `ConfigManagePanel`, `Configs`, `AccessRequests`, `Messages` (scope: `npx vitest run src/tg-mini`).

## ANTI-PATTERNS
- NEVER persist the Mini App JWT: `api.ts` keeps it in a module variable and deletes legacy `localStorage['tg_token']`.
- Do not auto-refresh on 401 inside `authenticate()` — the shared `tgFetch` retry already calls `/auth`; a second call duplicates "TG ID не привязан" notifications.
- Entry bundle policy: only the shell and navigation belong to the entry bundle; every screen (`Configs`, `AdminConfigs`, admin/extra pages) is a `lazyWithRetry` chunk served only after sign-in (`backend/app/routers/tg_mini/static.py`). The public entry must carry zero VPN stop words — `check:bundle:tg-mini` (`scripts/check-entry-chunks.mjs --mini-app`) has no allowlist (FE-46).
- t.me links MUST go through `Telegram.WebApp.openTelegramLink` / `openExternalLink()` — a plain `<a target="_blank">` does not work in the Telegram WebView.
- `Messages.tsx`: NEVER put `onActivity` in the feed effect deps (hold it in a ref — a "feed → list → feed" reload loop otherwise); do not poll the thread list while a dialog is open (`enabled: selected == null`); feed compared by tail id (`sameFeed`).
- `Configs.tsx`: a protocol hidden by policy must not appear in counters/badges — filter `group.nodes` through `isVpnTypeVisibleInPolicy` before counting.
- `MiniBottomNav`: badge polling goes through `useIntervalWhenVisible` with `restartKey: pathname` — the pathname restart is intentional (counters refresh after approving a request, Fider #46) — do not "fix" it.
- Form resets read `defaultProtocolsRef.current` so a background feature refresh does not wipe user selections (`AccessRequests`, `Clients`).

## HOTSPOTS
`pages/TrafficPage.tsx` 1539 (note: panel page, mounted with `embedded`; "all protocols" requested so awg2-enabled UI renders `amneziawg2_bytes`), `pages/UsersPage.tsx` 1214 (~20 dialogs), `ConfigManagePanel.tsx` 540, `CreateConfigDialog.tsx` 514, `api.ts` 344, `tg-mini.css` 1279 (dead page sections at ~1073–1122 and a duplicate `.tg-mini-empty-inline` block are known cleanup debt; 18 `!important` for bottom-sheet layout).
