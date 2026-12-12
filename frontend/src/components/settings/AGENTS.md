# SETTINGS COMPONENTS (components/settings)

46 files: the settings tabs rendered by `pages/SettingsPage.tsx` (13 sections) plus nested cards. One default-exported component per file; pure logic split into lowercase sibling modules (`publishWizardUi.ts`, `settingsLabels.ts`, `siteDiagnosticsReport.ts`, `updateGuidance.ts`, `notifyGroups.ts`).

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Add a settings section | `SettingsNav.tsx` (`SettingsSection` union, 13 ids) + `settingsLabels.ts` `SECTION_META` + `SettingsNav` icon map — three files must agree |
| Publish-access flow | `PublishAccessWizard` (730), `PublishAwaitDialog`, pure plan logic in `publishWizardUi.ts` (23 exports, most-referenced unit; used by `VpnNetworkTab` and `SharedDomainPublishSection` too) |
| Security/2FA/passkeys | `SecurityTab.tsx` 1077, `SecretsRotationWizard`, `PasskeysTab` |
| Backup/restore | `BackupTab.tsx` 1087 (`ADMIN_PANEL_ALWAYS_INCLUDED`, `RESTORE_WARNING`) |
| Feature toggles | `FeatureTogglesTab.tsx` 893 (`CORE_UI_MODULES`, `isLastEnabledCoreModule`, restart banner) |
| Panel ops/diagnostics | `PanelOpsTab` (Rebuild+Restart), `DiagnosticsTabs` (Runbook + ServerConfig, URL-param tabs via `useSearchParams replace:true`) |
| Telegram bot/relay settings | `telegram/` sibling dir (`useTelegramSettings` hook) — do not reimplement here |
| Telegram notify matrix | `BellNotifyMatrix.tsx` (optimistic toggle with rollback, `savingId` guard) |

## CONVENTIONS
- Shared chrome: `SettingsAlert` (65 refs, only warning|danger|info variants), `SettingsCard` family (23 refs — `SettingsCardFooter` exists but is NOT exported, don't import it), `SettingsChrome` (`SettingsToolbar`, `SettingsPanel`, `SettingsCollapsible`, `SettingsSectionHeader`, `SettingsStatCard`, `SettingsDangerZone`), `ToggleRow`, `Spinner`, `InlineProgressBar`.
- Confirmations via `useConfirmDialog()` + `<ConfirmDialogHost/>`; feature gates via `useFeatureModules().isEnabled` (flags here: alert_rules, openvpn, awg2, telegram, system_updates); module-private UPPER_SNAKE constants for presets.
- Loading: local `useState` + `let cancelled = false` effect guards (or unguarded `.finally` — both coexist; follow the file).

## ANTI-PATTERNS
- `ConfigDeliveryTab`: `PortalAppLinksCard` is deliberately rendered OUTSIDE the `openvpnEnabled` gate — app links do not depend on the OpenVPN module.
- `FeatureTogglesTab` stores the post-restart banner in `sessionStorage` (`RESTART_BANNER_KEY`) — do not convert to localStorage.
- `PublishAwaitDialog` blocks dismissal while `status === 'running'` (unless `allowDismissWhileRunning`) — deliberate guard against losing the publish result.
- `PasswordChangePolicyRow`/`SelfServiceLimitsSection`: `null` means "not loaded" — disable the control, never default the values.
- `SecurityTab.test.tsx` (jsdom) covers the IP-allowlist form; the rest of the directory has no tests — verify with typecheck/lint.

## HOTSPOTS
BackupTab 1087, SecurityTab 1077, FeatureTogglesTab 893, MaintenanceTab 878, PublishAccessWizard 730, RunbookTab 588, publishWizardUi 525 — ~63% of the chunk's lines. Quote dialect: `ConfigDeliveryTab.tsx`/`PanelRebuildCard.tsx` use double quotes+semicolons (older), rest single/no-semi.
