# TG_MINI ROUTERS KNOWLEDGE BASE

Telegram Mini App API + static UI, 12 modules under `APIRouter(prefix="/tg-mini")`. Distinct domain: nested-router package pattern, signed-cookie asset gating, Telegram-specific auth.

## WHERE TO LOOK
| Task | Module(s) |
|---|---|
| Init-data verification, token | `auth.py`, `helpers._verify_telegram_init_data` |
| Config list/send, visibility | `configs.py`, `me_configs.py`, `helpers.py` |
| User portal/redeem | `me_portal.py`, `me_redeem.py` |
| User settings (self-service limits) | `settings.py` (imports from `routers.settings`, `settings_telegram`) |
| Messaging / notifications | `messages.py`, `nodes.py` |
| Static shell/assets | `static.py` (`mini_app_page`, `mini_app_asset`) |

## CONVENTIONS
- `__init__.py` composes 9 bare sub-routers (no prefix/tags inside) + registers `/assets/{file_path:path}` and the `""` page route; big `__all__` re-export list — new sub-routers are wired there.
- Auth: `get_tg_mini_user` / `require_tg_mini_admin`; `tg_mini/helpers.py` is the shared hub (`_verify_telegram_init_data`, `_get_accessible_config`, `_send_config_file`, `_serialize_tg_node`).
- Feature gating at handler top in every module except `auth.py`/`public.py`; router-level `dependencies=[Depends(_require_user_messaging)]` on `messages.py`.
- Settings persistence via `_get_setting`/`_set_setting` from `app.services.app_setting_store` (underscore imports are normal).
- Static assets come from `backend/app/static/tg_mini` (`_STATIC_DIR`), NOT `frontend/dist`. Mini-app index gets `Cache-Control: no-cache, no-store, must-revalidate` (Telegram WebView caches it); lazy chunks get `no-store` 404 + `Vary: Cookie`.
- All `from __future__ import annotations`.

## ANTI-PATTERNS (THIS PROJECT)
- `static.py`: only entry-bundle JS reachable from `index.html` is public; any other `.js` without a valid asset-marker cookie gets 404, not 403.
- `public.py` is the only unauthenticated API route (`GET /tg-mini/config`, bot link only).
- HA shadows (`ha_primary_config_id IS NOT NULL`) must stay hidden from user config lists (`me_configs.py`).

## NOTES
- Missing bundle: `mini_app_page` returns 503 with the exact hint `cd frontend && npm run build:tg-mini` (writes `backend/app/static/tg_mini`).
- Tests: `pytest tests/test_tg_mini_*.py`; import smoke `tests/test_app_import_smoke.py` asserts root re-exports.
