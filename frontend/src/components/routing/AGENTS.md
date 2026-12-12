# ROUTING COMPONENTS (components/routing)

CIDR-routing UI: 28 components + `hooks/` (8 files). Sole external entry: `pages/RoutingPage.tsx`; hooks compose via `useRoutingPage.ts`. No barrel — tab components use `@/components/routing/X` even for siblings, hooks/leaf files use `./X`.

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Pipeline stage semantics | `utils.ts` `STAGE_TASK_TYPES`: stage 1 = refresh/dry-run/antifilter, 2 = generate/estimate/rollback, 3 = deploy — new task types go HERE, not in components |
| Workflow state / next action | `routingWorkflow.ts` `getRoutingWorkflowState` (12 refs; drives RoutingPage, ProvidersTab, CidrPipelineTab, AnalysisTab, RoutingWorkflowGuide) |
| Stage/status labels | `routingLabels.ts` (`STAGE_*`, `WORKFLOW_CHAIN`) + `utils.statusLabel`/`statusBadgeVariant`; backend status strings: ok/partial/error/never, queued/running/completed/failed/cancelled, success/skipped |
| Provider filtering | `providerFilters.ts` — generic over minimal `FilterableProvider`, decoupled from API types; most-tested (28 assertions) |
| Hook contracts | `hooks/types.ts`, not in the hook files; errors: `hooks/errors.ts` |
| Pipeline polling | `usePipelineTaskPoll` only (5 s, `getCidrBackgroundTask`, isolated from global ProgressContext) |

## CONVENTIONS
- Components `export default function` + local `interface XProps` (often `onX` callbacks + `readonly` for HA replicas); hooks are named `useX` exports with Russian JSDoc one-liners.
- String unions instead of enums (`RoutingTab`, `PipelineStage = 1|2|3`, `IngestKind`, `ConfirmAction`).
- Node-scope races: `createLatestRequest` guards every load — a request/result from a previous active node must be dropped.
- Tests: `providerFilters.test.ts`, `routingWorkflow.test.ts`, `utils.test.ts` (scope with `npx vitest run src/components/routing`).

## ANTI-PATTERNS
- Do NOT dual-poll `/cidr-db/status/summary`: auto-refresh fetches light meta only; full meta on initial load, manual refresh, or pipeline completion ("Pipeline progress comes from usePipelineTaskPoll (5s)").
- Routing mutations on HA replica are forbidden: `useCidrPipelineActions.guardMutation` is the single gate; every mutating button also honors `readonly`.
- Bulk selection must count from the FULL provider set (`ProviderFileSelection`), not the filtered list, so "Все (N)"/"Ошибки (N)" match what is selected.
- Do not suppress `react-hooks/exhaustive-deps` without a trailing `-- reason` comment (see `CidrScheduleCard.tsx`, `useRoutingData.ts`).
- Providers with no controller file after a fresh build are explicitly optional (`optionalCompileRemaining`).

## INVENTORY NOTES
- Internal-only modules (no external importers): `hooks/*`, `providerFilters`, `DeployPreviewPanel`, `RuntimeBackupsPanel`, `ProviderEditorDialog`, `ProviderFileSelection`, `ProviderFilterBar`, `PipelineStageProgress`, `CidrScheduleCard`; this directory's `utils.ts` is NOT `@/lib/utils`.
- Late-bound refs (`loadRef`, `loadPipelineMetaRef`) coordinate pipeline state because `useRoutingPipelineTask` is declared before `useRoutingData` — preserve that order.
- REFRESH_INTERVAL is re-declared locally in Traffic/Monitoring/Logs pages; the one here is not shared.

## HOTSPOTS
`AnalysisTab.tsx` 680 (parses DPI-checker log), `CidrPipelineTab.tsx` 607 (3-stage pipeline UI + deploy preview + confirmation), `ProvidersTab.tsx` 488, `useCidrPipelineActions.ts` 296, `useRoutingData.ts` 213 (in-flight dedup, node-scope guard, auto-refresh deadline — riskiest state logic), `routingWorkflow.ts` 308.
