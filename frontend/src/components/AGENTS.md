# FEATURE COMPONENTS (src/components)

Domain subdirectories + top-level shell components. No barrels — import by file path; default exports for components, named exports for helpers/types.

## TOP-LEVEL SHELL COMPONENTS
`Layout.tsx` (sidebar/header, badges, unread polling, theme; 377 lines), `NodeSelector.tsx` (+`NodeBadge`, `NodeStatusBadge`), `ProtectedRoute.tsx`, `FeatureGuardRoute.tsx`, `LazyPage.tsx` (wraps every lazy page, `reloadOnChunkError` — bypassing it loses reset-on-navigation), `ErrorBoundary.tsx`, `HaScopeEnforcer.tsx`, `ActiveNodeChangedBanner.tsx`, `ForcePasswordChange.tsx`, `RouteProgress.tsx`, `RouteRedirect.tsx`, `NodeUpdateDialog.tsx`, `ServerUnavailableScreen.tsx`. `awg2/` = AmneziaWG2 tabs + `utils.ts` (`AWG2_INSTALL_CMD`, presets, status meta).

## SUBDIRECTORY MAP
| Dir | Role | Biggest hotspot |
|-----|------|-----------------|
| `ui/` | shadcn-style primitives (own AGENTS.md) | — |
| `users/` | user admin dialogs/sections (own AGENTS.md) | `CreateUserDialog.tsx` 983 |
| `settings/` | settings tabs/cards (own AGENTS.md) | `BackupTab.tsx` 1087 |
| `routing/` | CIDR-routing UI + hooks (own AGENTS.md) | `AnalysisTab.tsx` 680 |
| `dashboard/` | client config cards: `ConfigCardsSection` 960, `ConfigCard` 791, `ClientActionsDialog` 1650, `CreateClientDialog` 592 | bulk/tag state machine |
| `monitoring/` | charts/connections/NOC primitives; `MonitoringConnectionsList` 784 (row model `ovpn|wg|awg2-<node>-<client>-<address>` must match rate-map keys) | shared chart contracts |
| `nodes/` | node CRUD UI; `NodeSyncGroupSection.tsx` 1318 (HA groups) | HA sync/verify dialogs |
| `notifications/` | `NotificationBell` (mounted in Layout, exactly one), feed, cards; only dir with a UI test (`NotificationCard.test.tsx`) | snooze/unread logic |
| `protocols/antizapret/` | `AntizapretConfigTab` 505 + schema-driven config cards | port-conflict guard (OPENVPN_BACKUP_TCP vs 443) |
| `protocols/openvpn/` | `OpenVpnPanelTab`, BufferGuard 708, Tuning 571 | 60 s window thresholds — do not rescale |
| `proxy/` | `ProxyHubView`, `RemoteHostsCard` 533 (max 8 remote hosts) | shared `firstNonEmptyRemoteHost` |
| `telegram/` | panel-side Telegram settings; `TelegramSettingsPanel.tsx` 968 + `useTelegramSettings.ts` 434 | panel must not call the hook itself |
| `traffic/` | `TrafficClientDetails` 738, `TrafficUsersView`, `TrafficPeriodControls` | chart colors are traffic classes, not protocols |
| `warper/` | AZ-WARP tabs; `SettingsTab.tsx` 1068; shared `utils.ts` (14 importers) | fake subnet must not be 198.18.0.0/15 or 172.16.0.0/12 |
| `shared/` | `ConfirmDialog`+`ConfirmDialogHost` (45 refs), `AppDialog` (15), `PageSectionHeader`, `ResponsiveDataView`, `SelfServiceLimitsForm` | house dialog/confirm primitives |
| `edit-files/` | `DiffPanel`, `TransferFilesDialog` | consumed by EditFilesPage |
| `messages/` | `ChatThread` — callbacks MUST stay in refs or the load loop restarts infinitely | — |
| `nav/` | `sidebarNav` (`SIDEBAR_NAV`, feature+role gating), `sidebarPrefs`, `SidebarNavGroup` | expand on click only |
| `noc/` | presentational NOC widgets: `MetricCard`, `StatusPanel`, `NocConnectionFilters` | filter types shared with monitoring |

## CONVENTIONS
- Charts ALWAYS through `monitoring/ChartResponsive` — CSP forbids inline style; heights only 180/220/240/260/280/300 (CSS rules in `src/styles/index.css`).
- Chart colors centralized: protocol colors via `protocolKey()` in `@/lib/vpnTypes`; NEVER reorder `MONITORING_SLICE_COLORS` without the matching `.monitoring-slice-dot-*` CSS; never key colors off display labels.
- Geo/ISP normalization (`normalizeIspName`) is for chart grouping only — never rewrite displayed addresses.
- Dialogs controlled (`open`, `onOpenChange`), report via `onNotifySuccess/onNotifyError/onRefresh`; long actions under `withProgress`/`trackBackgroundTask`; list pages use `PAGE_SIZE = 25` + `ResponsiveDataView` + `Table`.
- Feature gating per-module `useFeatureModules().isEnabled` (not role-only); HA replica mutations disabled via `useHaReplicaReadonly()`.
- Async loads use `cancelled` flags or `createLatestRequest` to drop stale responses; polls via `useIntervalWhenVisible`.
- Two quote dialects coexist (single/no-semi standard; `antizapret/`, some settings files double+semi) — match the file you edit.

## ANTI-PATTERNS
- Do not nest a Radix dropdown inside the bell popover (test pins an inline button instead).
- Do not add a second `NotificationBell` or SSE source; do not duplicate `ToggleRow` (use `settings/ToggleRow`).
- `ConfigOwnerSelect` must keep the selected owner in the filtered list even when it does not match the query.
- Monitoring block actions apply to the whole client (`banned_clients` by common name), not one device.
- No `console.log`, no `as any`, no `eslint-disable` without a reason comment.
