# tests — BACKEND PYTEST SUITE

~210 test modules + `fixtures/schema_2_25_1.sql` (frozen 2.25.1 DDL — never regenerate from current models; migration tests load it via `executescript`). All test functions are sync; no pytest-asyncio (async paths via `asyncio.run`/`AsyncMock`).

## COMMANDS
```bash
cd backend && PYTHONPATH=. pytest tests/ -q --tb=short   # full suite (CI parity)
cd backend && PYTHONPATH=. pytest -q -m "not slow"       # fast iteration
cd backend && pytest tests/test_app_import_smoke.py -q   # import-chain gate (nginx 502 sentinel)
```
Run from `backend/` with `PYTHONPATH=.` and `NODE_AGENT_MODE=dev`. Tests never need network, systemd, nginx or a live DB.

## CONVENTIONS
- `conftest.py` bootstraps `sys.path` and installs two autouse write guards: writes to `backend/.env`, `node_agent.env`, `proxy_agent.env`, `/etc/**`, `/root/antizapret/**` (via patched `open`, `os.*`, `shutil.*`, `tarfile`) raise `AssertionError`. New tests write only under `tmp_path`.
- No shared DB fixture — copy the local pattern per file: `create_engine("sqlite://", poolclass=StaticPool)` + `Base.metadata.create_all` + `sessionmaker` (conftest defaults it to `autoflush=False`, as in production: commit or flush seeded rows); file-backed SQLite only for migration/lock tests. Migration tests monkeypatch `database.engine`/`SessionLocal` globals, then `run_db_migrations()`.
- `conftest.py` fixtures: `cidr_task_store` (CIDR tasks on a real SQLite file), `no_full_read`; bcrypt runs with cheap rounds in tests.
- FastAPI tests build a throwaway `FastAPI()` + `include_router(prefix="/api")` + `TestClient`; auth via `app.dependency_overrides[require_admin/get_db]`.
- Seam is `monkeypatch.setattr` on module singletons; adapters/binaries (`subprocess`, SSH, iptables, Telegram) are always faked — never executed.
- Datetimes stored naive UTC (`now(timezone.utc).replace(tzinfo=None)`).
- Private symbols (`_apply_total_route_limit`, `_read_controller_content`, `EnvFileService._exclusive`, `node_sync.replicate._handle_*`) are deliberately imported — renaming them breaks tests.
- Assert status codes, error codes, fields and stored state — not Russian user-facing wording; messages may change without touching tests. Older tests that still pin wording are not a pattern to copy.
- New tests go into the module's existing `test_<module>.py`; no per-audit/per-wave files. One test per bug, variants via `pytest.mark.parametrize`. Skip tests for one-line fixes and copy changes (root AGENTS.md CONVENTIONS).
- `pytest.mark.slow` is opt-in for heavy files (key rotation, token rotation, SSH pool, restore dedup).
- AST source-scan tests (`test_role_access_matrix.py`) parse handler source — handler/module names are pinned contracts.

## ANTI-PATTERNS
- Never write live env/host paths, never hit real hosts (SSH, ipset, Telegram API).
- Do not bypass security gates in tests: role matrix and Mini App scope tests are fail-closed nets; ungated handlers must fail them.
- Schema changes require updating legacy-schema fixtures (`_create_legacy_schema`, `schema_2_25_1.sql`), not just models.
- No skip/xfail to mask failures — only `pytest.skip("needs root, ...")` for missing host capabilities.

## HOTSPOTS
`test_unlock_codes.py` (1559), `test_client_portal.py` (1456), `test_vpn_state_sync.py` (580), `test_ssh_tunnel_pool.py` (548, slow), `test_role_access_matrix.py` (AST coupling), `conftest.py` (global guards). Thread-heavy tests are the flakiness risk.
