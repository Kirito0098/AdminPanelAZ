# ROUTERS KNOWLEDGE BASE

HTTP boundary only: 45+ modules, 250+ routes, all mounted in `main.py` under runtime `_API_PREFIX`. Handlers validate/authorize and delegate to `app.services.*`. Child: `tg_mini/AGENTS.md` (Telegram Mini App API + static UI).

## CONVENTIONS
- Sync `def` handlers with `db: Session = Depends(get_db)`; async only for WebSocket (`server_monitor`), `telegram_webhook` and Mini App `send_my_message`. SSE endpoints are sync `def` that return an async generator: DB calls must not run on the event loop.
- Auth deps: `require_admin` (admin-only), `get_current_user` (any), `get_tg_mini_user`/`require_tg_mini_admin` (mini-app). `users`/`unlock_codes` accept either admin session or mini-app token via decorators.
- Every mutating admin handler calls `log_action(...)` (`app.services.action_log`).
- Feature gating per handler: `get_feature_service()` + `module_disabled_message()` via `app.services.feature_guards`; `require_vpn_type` for protocol-scoped modules.
- Long operations: return `202 Accepted` + task URL, submit via `background_task_service`, pre-check `assert_heavy_apply_idle`.
- HA safety: mutating client/config ops call `require_ha_primary_for_client_ops` / `require_ha_primary_for_node_activation` (`node_sync.groups`).
- Response models always declared from `app.schemas`; missing response_model fields silently drop payloads (past NotificationItem bug).
- Two prefix styles: prefix-based routers vs `APIRouter(tags=["maintenance"])` with fully-written paths (`settings_telegram`, `settings_vpn_network`, `maintenance`, `settings_reboot`, `settings_cloudflare`, `session`). `ip_blocked` is mounted unprefixed and builds its own absolute paths.
- Some request models live locally in the router (`client_access.py`, `routing.py`), not `schemas.py`.
- Import cycles broken by function-local imports (`auth.py`, `client_templates.py`, `maintenance.py`).
- User-facing `detail` strings Russian; deliberate 404-not-403 for other users' resources.

## ANTI-PATTERNS (THIS PROJECT)
- `/api/nodes` is ALWAYS_ALLOWED — middleware never gates it; handlers must check `is_proxy_nodes_enabled()` / `is_nodes_enabled()` themselves (`nodes.py`).
- Broad `except Exception:  # noqa: BLE001` keeps partial success (awg2, nodes, routing, openvpn_tuning, Telegram calls). Do not "fix" by letting one error abort the batch without checking the user-visible warning contract; never fail a panel decision because Telegram is down.
- Test-only seams in production modules: `auth._complete_telegram_login`, `client_access._owner_for_client`, `notifications._db_session_factory` (monkeypatched), `maintenance` re-exports for legacy importers. Renames are cross-cutting; new code should import canonical modules.
- `settings = get_settings()` module globals snapshot at import (auth, client_access, nodes, ip_blocked, backups).

## HOTSPOTS
| File | LOC | Why |
|---|---|---|
| users.py | 2441 | largest: CRUD + access requests + bulk + provisioning + TG receipts |
| nodes.py | 1322 | 27 routes, transport/SSH + HA + feature logic |
| auth.py | 917 | login/2FA/passkeys/Telegram OIDC |
| client_access.py | 1033 | per-VPN-type block/expiry/limit flows |
| configs.py / cidr_db.py / backups.py / security.py | 768/741/654/538 | CSV import-export, CIDR pipeline, restore, scanner bans |

## COMMANDS
```bash
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest -m "not slow"   # focused: tests/test_<router>...
cd backend && .venv/bin/ruff check .                        # CI gate
```
Import smoke: `PYTHONPATH=. python -c "from app.main import app"`.
