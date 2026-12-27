# ROUTE PAGES (src/pages)

20 route-level pages, one default-export component each. Route wiring: `App.tsx` (LoginPage eager, PortalPage lazy), `AppShell.tsx` (all admin pages lazy via `lazyWithRetry` + `FeatureGuardRoute`).

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Feature availability | route level only — `FeatureGuardRoute feature=…` in AppShell; pages must NOT duplicate |
| Admin-only gating | in-component redirect: `if (user?.role !== 'admin') return <Navigate …/>` (AntizapretConfig→/routing, OpenVpnPanel/ProxyHub→/) |
| Embeddable page | accept `{ embedded?: boolean }` (SubscriptionPage): skip auth redirect, tighter spacing |
| Testable page logic | extract to `@/lib/*` (dashboardSummary, portalNodes, profileDownloadName) |

## CONVENTIONS
- Pages compose `@/components/<domain>/` subcomponents; internal helpers stay module-private.
- Backend access only via `@/api/client`/domain modules; base from `@/lib/panelBase`. Only raw `fetch` in scope: `LoginPage.refreshCaptcha` (needs `X-Captcha-Id` header + blob image).
- Every page header passes `docsHref={DOCS.<page>}` to `PageSectionHeader` (keeps in-app docs links in sync).
- Errors: `err instanceof ApiError ? err.message : '<Russian fallback>'`; toasts via `useNotifications()`.
- URL state: `SettingsPage` reads `:section?` and validates with `isValidSettingsSection`; `MessagesPage` keeps `?user=`; `/logs` redirects to `/monitoring?tab=logs`.
- Polling: `useIntervalWhenVisible`; background tasks via `trackBackgroundTask` (task state lives in `useBackgroundTaskState`, so action-only consumers do not re-render). Live data via `openMonitoringStream` (StreamHandle); the MonitoringPage timer only asks the server when the stream failed or went silent.
- Data of the active node: every loader goes through `useLatestRequest(activeNodeId)`, so late answers of the previous node are dropped.
- `eslint-disable-next-line react-hooks/exhaustive-deps` only with a trailing `-- reason` comment.

## ANTI-PATTERNS
- Never add unguarded privileged UI: keep the role redirect or `embedded` bypass on every admin page (backend enforces too, but UI relies on this pattern).
- Never move feature gating into pages; `FeatureGuardRoute` is the single place.
- `EditFilesPage`: saving `custom.lua`/`custom2.lua`/`custom3.lua` restarts kresd — do NOT invoke `doall.sh` for these files; panel rolls back if the resolver fails.
- `NodesPage`: rotating a node API key requires agent ≥1.11.0 (1.8.0 can lose the new key on restart); key lands in `backend/node_agent.env` mode 600 — never edit it by hand on the server.
- No `as any`, no direct `localStorage`/`document.title` manipulation.

## HOTSPOTS
- Biggest first: `NodesPage.tsx` (many dialogs, bulk actions), `MonitoringPage.tsx` (tab hub, lazily mounts Traffic/Logs/ServerMonitor), `TrafficPage.tsx` (period and retention logic), `UsersPage.tsx`, `EditFilesPage.tsx`, `LogsPage.tsx` (each tab loads and fails on its own), `ServerMonitorPage.tsx`, `PortalPage.tsx` (unauthenticated surface — security-relevant).
- Page tests are colocated (`<Page>.test.tsx`); add a case there, not a new file.
