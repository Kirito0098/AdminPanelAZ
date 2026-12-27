# CIDR SERVICES KNOWLEDGE BASE

CIDR routing pipeline: provider list CRUD (`cidr/` root) + compile/deploy/apply stages (`pipeline/` subpackage, 30 files, ~8.4k LOC). Distinct domain: two databases, background pipeline tasks, route budget.

## STRUCTURE
- `service.py` — `CidrRoutingService`: provider/route-file CRUD, atomic writes.
- `apply_pipeline.py` — sync → doall → profiles → multihome apply with per-node locks.
- `cidr_tasks.py` / `cidr_scheduler.py` / `cidr_notify.py` — cooperative-cancel tasks, nightly cron, Telegram notify.
- `pipeline/orchestrator.py` — ingest → compile → deploy → apply → rollback composition.
- `pipeline/db_service.py` — `CidrDbUpdaterService` (2.4k LOC, highest risk): provider download/ASN/parallel fetch/persist.
- `pipeline/db_pipeline.py` — DB → route files; `route_limits.py` budget allocation; `geo.py`/`antifilter.py`/`dpi.py` filtering; `ipv4_ranges.py` integer range math (use it instead of `ipaddress` for whole pools); `deploy.py` artifacts/backup; `constants.py` `LIST_DIR` etc.

## CONVENTIONS
- Two DBs: main SQLAlchemy session + CIDR SQLite (`CidrSessionLocal` from `app/cidr_database.py`). `CidrDbUpdaterService(db=..., cidr_db=...)`.
- Underscore names are cross-module API here (`_matches_region_scope`, `_allocate_route_budget`, `_artifact_path`) — renames break callers/tests.
- Provider catalog is code, not DB: add a provider = `IP_FILES` + `PROVIDER_SOURCES` (+ DPI maps) entries.
- Progress callbacks `(percent, stage)`; task runners own 0/100 and clamp monotonic.
- Env limits read directly from `backend/.env` (`CIDR_DB_*_WORKERS`, `OPENVPN_ROUTE_TOTAL_CIDR_LIMIT`), bypassing pydantic Settings.
- Concurrency is in-process (`threading` locks), valid for single uvicorn worker only.
- Result dicts with Russian user-facing text; `HTTPException` only for API/validation (404/409/400).
- `provider_meta.refresh_status`: `ok`/`partial`/`error`/`running`/`never`. `running` is written before a pool replacement; compile and antifilter readers accept only `ok`/`partial`, everything else is treated as unusable. `partial` also covers a failed direct source while another source of the same provider returned data.
- `provider_cidr.region_scope`/`country_codes`: NULL means "no geo data", `''` is legacy and normalized by the startup backfill in `run_cidr_db_migrations`. Geo selection, antifilter filtering and the counts budget live once (`_select_scoped_cidrs`, `_apply_antifilter`) and build and estimate share one plan (`_plan_cidr_files`).
- Manual CIDRs live in `provider_manual_cidr` (main DB, `pipeline/manual_entries.py`), never only in the pool or in `custom-ips.txt`: the pool is replaced and the file is a build result. Write list files through `list_files.py`.
- Lazy imports inside functions to break cycles.

## ANTI-PATTERNS (THIS PROJECT)
- Never overwrite a last-good artifact with an empty file; preserve the previous provider pool on total failure or ≥50% drop, and never delete a pool before its replacement data was parsed and validated (antifilter refresh, provider CSV import are single-transaction replacements).
- Never delete a provider pool or antifilter pool outside the replacement transaction: a crash must leave the previous rows intact, not half of the new ones.
- Never widen an explicit deploy selection to all artifacts; only `ALLOWED_ARTIFACT_FILES` deployable.
- `_allocate_route_budget` is the single source of truth for build AND preview; deterministic ordering.
- HA replication errors are warnings, never deploy failures.
- `apply_slot` raises 409 if busy; direct callers must go through it (never apply twice on one node).
- Never write CIDR lists non-atomically (sibling temp + `os.replace`, backup existing first).
- Only validated IPv4, `prefixlen > 0`; falsy scopes normalize to `["all"]`.
- AWG2 route refresh and disk-cache writes are best-effort — never fail the refresh/apply for them.

## COMMANDS
```bash
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest tests/test_cidr_*.py -q     # 16 files
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest tests/test_cidr_pipeline_lock.py tests/test_apply_pipeline_unified.py -q
.venv/bin/ruff check app/services/cidr
```
