# USERS COMPONENTS (components/users)

26 files: user-admin dialogs, sections, table/card views. All consumed by the Users page and siblings; no barrel — import by path, default exports (named only for payload types).

## STRUCTURE (four layers)
`UserCard` (tab shell) → domain sections (`UserAccessSection` 586, `UserAccessControlSection` 487, `UserConfigsSection`, `UserTrafficSection`, `UserRightsSection`, `UserAccountSection`, `UserVisibilitySection`, `UserStatsSection`, `UserHistorySection`) → `UserSection` wrapper → dialogs (`CreateUserDialog` 983, `PresetsDialog` 514, `AccessCooldownDialog`, `SuspendUserDialog`, `BulkNodesDialog` 447, `AccessRequestsDialog` 445, `BulkUsersActionDialog`, `BulkUsersNotifyDialog`). List views: `UsersTable` (dense) + `SubscriberCard` (Mini-App-style cards) with `UsersFilters` + `UsersBulkBar`.

## CONTRACTS
- `CreateUserPayload` (named export from `CreateUserDialog`): `mode: 'provision' | 'from_existing'`, username, node_ids, protocols, config ids/quota, access_until, panel_login, preset_id — the create/approve API body; changes must match `@/api/users`.
- `UserCardProps` callbacks `onSave/onDelete/onRefresh`; `UsersTable` sort keys from `@/lib/usersListPrefs`.
- `nodesMissingAwg2` / `nodesAwg2Unknown` live in `@/lib/userPlanHelpers` (shared by `CreateUserDialog` and `UserAccessSection`): `awg2_installed === false` is known missing and blocks AWG 2.0; `null`/`undefined` (old agent or failed probe) is unknown — do not disable AWG 2.0 or strip it from the plan, only show a soft warning.

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Create/provision a user | `CreateUserDialog` (wizard + approve-request mode) |
| Access/preset matrices | `UserAccessSection`, `UserAccessControlSection`, `PresetsDialog` |
| Bulk operations | `UsersBulkBar`, `BulkNodesDialog`, `BulkUsersActionDialog`, `BulkUsersNotifyDialog` |
| Suspension/cooldown | `SuspendUserDialog`, `AccessCooldownDialog` |
| List view prefs | `UsersFilters` (`USERS_FILTER_IDS`, `StaleFilter`) + sort keys in `@/lib/usersListPrefs` |

## CONVENTIONS
- App dialogs built on `@/components/shared/AppDialog` (9 of the dialogs do); never raw `ui/dialog`.
- Feedback via `useNotifications()` / `useProgress().trackBackgroundTask` — never local toasts or `window.confirm`.
- Forms keep a local draft and diff against the last-saved snapshot (`PlanDraft`, `sameDraft` in `UserAccessSection`) for dirty state; parents get `onDirtyChange`.
- Feature gating: `useFeatureModules().isEnabled('user_provisioning' | protocol keys)`.
- Heavy content code-split: `UserCard` lazy-loads `UserHistorySection` ("история грузится отдельным чанком").
- Dates via `@/lib/datetime`, bytes via `@/lib/trafficFormat`, node labels via `@/lib/nodeLabels`, protocol labels via `@/lib/vpnTypes` — do not hand-roll.

## ANTI-PATTERNS
- No tests target this directory — verify with typecheck/lint.
- Known duplication debt (do not add to it): `configOptionSubtitle`, `protocolEnabled` helpers and `User`/`UserProvisioningCard` prop plumbing repeat between `CreateUserDialog` and the sections.

## HOTSPOTS
`CreateUserDialog.tsx` 983 (three-step wizard `who | access | summary` + approve-request mode, ~20 useState), `UserAccessSection.tsx` 586 (provisioning plan editor with background-task tracking), `PresetsDialog.tsx` 514, `UserAccessControlSection.tsx` 487.
