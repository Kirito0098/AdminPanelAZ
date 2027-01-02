# PURE HELPERS (src/lib)

Named-exports-only TypeScript modules; one concern per file; no React except `lazyWithRetry.ts`. No barrel — import `@/lib/<module>` directly.

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Date/time formatting | `datetime.ts` — THE only path for backend timestamps |
| Byte/traffic formatting | `trafficFormat.ts` (`formatBytes`, `totalTraffic`) |
| Protocol labels/colors | `vpnTypes.ts` (`protocolLabel`, `protocolKey`, `PROTOCOL_CHART_COLORS`, `PROTOCOL_ORDER`) |
| Russian UI labels | `uiLabels.ts`, `plural.ts` (`pluralRu`), `actionLogLabels/Details`, `haBadgeLabel` |
| Storage | `safeStorage.ts` (`createStorage(prefix)`) |
| Node-scope races | `latestRequest.ts` (`createLatestRequest`, `runLatest`) |
| Panel/API base URLs | `panelBase.ts` |
| Docs links | `docsUrls.ts` (`DOCS`, `AZ_PROXY_SH_DOCS_URL`, `FEEDBACK_URL`) |
| Config-card logic | `configCardUtils.ts` (619 lines, ~25 exports; tests: `configCardUtils.*.test.ts`) |

## CONVENTIONS
- datetime contract: backend sends naive UTC strings; `parseTimestamp` reinterprets them as UTC, `formatDateTime`/`formatRelative` render in the active timezone set via `setActiveTimeZone`. Never `new Date(backendString)` or `toLocaleString` on backend timestamps elsewhere.
- Prefs modules follow `loadX()/saveX()` + `DEFAULT_*` + typed unions (`configCardViewPrefs`, `usersCardViewPrefs`, `usersListPrefs`, `clientsTrafficPeriod`).
- `expectedNode.ts`: admins send their tab's node in `X-Work-Node-Id` (409 `work_node_unavailable` when it is gone), other users send `X-Expected-Node-Id` (409 `active_node_changed` when stale); the tab's choice lives in `sessionStorage`, the last one in `localStorage`; module-global tracker + listeners, no store library.
- Storage is resilient by contract: `safeStorage` swallows SSR/private-mode/quota errors; deliberate exceptions keep raw storage — `accessToken.ts` (in-memory JWT, never persisted), `webSession.ts` (raw `sessionStorage`), `theme.ts` (raw `localStorage['theme']`).
- Tests colocated `*.test.ts` (authBoot, configCardUtils x2, dashboardSummary, loginRedirectParams, serverConfigSelection); vitest config lives in `vite.config.ts`.

## ANTI-PATTERNS
- `clientName.ts` regex must stay identical to backend `backend/app/services/client_names.py` — change both together.
- Never persist the access JWT; `migrateLegacyAccessToken` one-shot deletes legacy `localStorage['token']`.
- Never interpret a zone-less backend timestamp as browser-local.
- A tab must never silently swap its node: expected-node header is mandatory on writes; stale-node answers must be dropped (use `latestRequest`).

## HOTSPOTS
- `configCardUtils.ts` 619, `haSyncSummary.ts` 506 + `haVerifySummary.ts` 394 (defensive parsing of arbitrary task JSON), `actionLogDetails.ts` 413, `configCardViewPrefs.ts` 260, `buildLightDiff.ts` 177 (Myers diff), `datetime.ts` 141, `expectedNode.ts` 140.
- Highest fan-in symbols: `cn` (151 importers), `formatDateTime` (34), `protocolLabel` (38), `formatBytes` (15) — signature changes ripple across the whole frontend.
