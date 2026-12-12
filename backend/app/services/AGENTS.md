# SERVICES KNOWLEDGE BASE

Business logic layer: 243 flat Python modules (~90k LOC), no package re-exports — always `from app.services.<module> import ...`. Plain modules over a passed-in `Session`; classes only for stateful services/queues. No DI container.

## WHERE TO LOOK
| Task | Module(s) |
|---|---|
| Node access / VPN ops | `node_manager` (`get_adapter_for_node`, `get_active_node`), `node_adapter` (Local/Remote/Proxy adapters) |
| Background tasks | `background_tasks` (`BackgroundTaskService`, `enqueue_*`, `assert_heavy_apply_idle`), `background_gate` (`run_background_step`) |
| Panel settings | `app_setting_store` (`_get_setting`/`_set_setting` — private names are public API, 253+ import sites) |
| Notifications | `admin_notify` (`admin_notify_service` singleton), `admin_panel_notifications` (bell) |
| Audit | `action_log.log_action` |
| Feature toggles | `feature_guards.get_feature_service` (77 importers), `feature_toggles` (state lives in `.env`) |
| Env/file writes | `env_file.EnvFileService` (flock), `atomic_file` (atomic_write_text/bytes, 600 perms) |
| Rate limiting | `rate_limit.sliding_window` + per-domain limiters |
| Time/helpers | `shared_helpers` (`as_utc`, `utcnow_naive`), `notify_time` |
| Access policy | `access_policy.AccessPolicyService`, `policy_service_for_node` |
| Backups | `backup_manager`, `backup_scheduler`, `backup_overlays` |
| Client portal | `client_portal` (30 importers), `portal_link_settings` |
| OpenVPN | `openvpn_management`, `openvpn_pki`, `openvpn_buffer_guard` |
| Telegram bot API | `telegram_api` (`send_message`, 36 import sites), `telegram_bot`, `telegram_transport` |
| Users/lifecycle | `user_provisioning`, `user_access_requests`, `user_subscription`, `unlock_codes` |
| Traffic | `traffic/` package (`collector`, `maintenance`, `worker`) |
| CIDR routing | `cidr/` package — see `cidr/AGENTS.md` |
| HA replication | `node_sync/` package — see `node_sync/AGENTS.md` |
| Telegram bot handlers | `telegram_bot_handlers/` — see `telegram_bot_handlers/AGENTS.md`; `telegram_widgets/` (DB-backed interactive cards) |
| NOC/monitoring | `noc_report`, `monitoring_overview`, `server_monitor` |
| Workers | `lifespan_workers` — the ONLY place background loops are started |

## CONVENTIONS
- `from __future__ import annotations` + PEP 604 unions in nearly all files; naive UTC datetimes (`as_utc` normalizer); protocol `Literal["openvpn","wireguard","amneziawg2"]`.
- Service singleton pattern: class + module-level `xxx_service` instance; routers import the instance. Tests monkeypatch these globals — do not convert to `app.state`.
- AppSetting + `backend/.env` dual write; env mutations only via `EnvFileService`.
- Worker loops: `async def run_*_loop()`, `while True` + `run_background_step` + `asyncio.sleep`; toggles re-checked per tick so features flip without restart; leader-only start via `WorkerLeaderLock`.
- Blocking work goes to `long_task_executor.run_long_task`, not `asyncio.to_thread`.
- Cross-process locking = `fcntl.flock` on dedicated lock files.
- Node access only via adapters (`node_manager.get_adapter_for_node`); subprocess with argv lists, never `shell=True`/`os.system`.
- Settings-domain errors raised as `HTTPException` subclasses defined inside the service, so routers don't build messages.
- User-facing strings Russian, inline; no i18n catalog except `telegram_bot_i18n`.

## ANTI-PATTERNS (THIS PROJECT)
- Never consult the "active node" implicitly — pass the explicit node that owns the config/client.
- Never hold a DB transaction across a network call to a node (SQLite single-writer; `sqlite_tx_watchdog` only logs).
- Never rewrite sticky block reasons (`user_suspended`, `user_traffic_limit`) to `manual_permanent`/`access_expired`.
- Historic feature-toggle key names must not change (drop stored state). `/api/nodes` never enters toggle path maps — handlers self-check.
- Broad `except Exception` only with `# noqa: BLE001` + reason comment stating why the failure is tolerable.
- Never force `Secure` on the refresh cookie just because `APP_ENV=production`.
- Never touch `/root/antizapret`, live VPN runtime, or host scripts (`scripts/*.sh`, systemctl, nginx) without an explicit task; tests must inject a runner callable.
- `can_view_config` does NOT imply `can_mutate_config` (portal depends on this); mutations need owner AND `can_manage_configs`.

## HOTSPOTS
node_adapter 2446 / panel_publish_info 1236 / admin_notify 1747 / access_policy 1605 / feature_toggles 1609 / antizapret 1577 / warper 1593 / user_access_requests 1576 / client_portal 1376 / awg2 1370 / site_diagnostics 1160 / background_tasks 1066.
