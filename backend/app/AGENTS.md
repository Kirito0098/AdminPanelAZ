# BACKEND/APP KNOWLEDGE BASE

FastAPI panel backend core: bootstrap, settings, auth, models/schemas, hand-rolled SQLite migrations, middleware. Python 3.12+, FastAPI + SQLAlchemy 2.0 sync ORM, pydantic v2, PyJWT, bcrypt. No Alembic, no async ORM.

## STRUCTURE
```
main.py           # app entry; lifespan, seed_database(), router mounts, SPA/portal/assets
config.py         # Settings(BaseSettings), ~190 env fields; get_settings() lru_cached
auth.py           # JWT/bcrypt primitives + FastAPI deps (get_current_user, require_admin, tg-mini gates)
database.py       # 2.8k LOC: engine, SessionLocal, ~45 hand-written _migrate_* fns, migrations_lock
models.py         # all main-DB ORM models (54 classes) + enums
schemas.py        # ~300 pydantic request/response models + publish validators
paths.py          # resolve_backend_path / resolve_sqlite_db_path (relative to backend/, not cwd)
cidr_database.py  # second engine for bulk CIDR DB (data/cidr/cidr.db); cidr_models.ProviderCidr
middleware/       # security stack, intentional order (see below)
constants/public_routes.py
```
Children: `routers/AGENTS.md`, `services/AGENTS.md`.

## CONVENTIONS (deviations only)
- No Alembic: `create_all` + ordered idempotent `_migrate_*` in `database.py`, each wrapped in `_migration_transaction()` (SQLite BEGIN IMMEDIATE; pysqlite never emits BEGIN before DDL). One-shot backfills flagged in `app_settings`. No down-migrations; migrations run only at startup.
- Two SQLite DBs, two engines/declarative bases: main + cidr DB. Same pragmas (WAL, busy_timeout=30000, foreign_keys=ON). `ProviderCidr` re-exported from `models` for import compatibility.
- `settings = get_settings()` snapshotted at import in many modules — config changes need process restart.
- Panel lives under optional `ACCESS_PATH`: routers mount with runtime `_API_PREFIX` from `app.services.panel_paths`; never literal `/api`. Public portal API also mounted at root `/api` when set.
- JWT: HS256, claims `sub`, `role`, `tv` (token_version), optional `sid`; types access / 2fa_pending / tg_mini. Endpoint opt-ins are function attributes set by decorators (`tg_mini_token_allowed`, `allowed_before_password_change`), checked via `request.scope["endpoint"]`.
- Naive UTC datetimes everywhere. User-facing strings are Russian; identifiers/logs English.
- Sync SQLAlchemy inside async middleware via `run_in_threadpool`.
- Middleware order (last added = outermost): ip_restriction → feature_guard → portal_host_path_gate → ApiRateLimit → CORS → HttpSecurity → ActiveSession → ExpectedNode.

## ANTI-PATTERNS (THIS PROJECT)
- Never trust `X-Web-Session-Id` header; session id comes from the token.
- Never block the event loop with SQLite in middleware.
- Disabled panel login must be indistinguishable from wrong credentials (same 401 detail).
- Never use CSP nonces on `/tg-mini` (breaks Telegram WebView initData); that path gets `'unsafe-inline'` + frame-ancestors.
- Scanner-probe paths must 404, not serve SPA HTML. OpenAPI/docs disabled by default, gated by `openapi_docs_enabled`.
- Never force per-node `mtls_enabled` from deprecated global `NODE_AGENT_MTLS_ENABLED`.

## COMMANDS
```bash
cd backend
# uvicorn app.main:app runs migrations at startup; default DATABASE_URL = live data/adminpanel.db, :8000 = live panel - never on this host
NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest -q -m "not slow"   # fast suite; drop -m for full
.venv/bin/ruff check app                                        # py312, line 120, E/F/I minus E501/E402/F401/F841/I001
python -m compileall -q app
```

## NOTES
- Largest files: database.py 2880, schemas.py 2859, models.py 1186, main.py 641.
- SPA serving optional (`serve_frontend` + `frontend_dist_path`); nginx otherwise owns the UI.
- Production host: never run migrations/deploy scripts against live data (see az-db-migrations skill for the migration contract).
