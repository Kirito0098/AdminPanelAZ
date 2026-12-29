# PROJECT KNOWLEDGE BASE

**Generated:** 2026-12-12
**Commit:** f7acd28b
**Branch:** release/2.27.2

## OVERVIEW
AdminPanelAZ: VPN panel (OpenVPN/WireGuard/AmneziaWG) with HA node replication, Telegram bot + Mini App, CIDR route pipeline. FastAPI + SQLAlchemy 2 (sync, SQLite WAL: backend/data/adminpanel.db + cidr/cidr.db, no Alembic - hand-rolled idempotent startup migrations), React 18 + Vite 6 + Tailwind 3 + shadcn/Radix. Panel 2.27.x, node agent 1.18.3. Deployment: install.sh + systemd + nginx (scripts/*.sh).

**LIVE PRODUCTION SERVER** - this checkout IS the running deployment (serves frontend/dist directly). Never run install.sh, scripts/*.sh (except run-shell-tests.sh), systemctl, nginx, migrations, npm run build / build:all. Build into /tmp; never write backend/data, /root/antizapret, /etc/nginx; never restart adminpanelaz* units without explicit request.

## STRUCTURE
```
/opt/AdminPanelAZ/
├── backend/app/         # FastAPI core, 45+ thin routers, 243 flat service modules
│   ├── routers/         # HTTP boundary only; /api/nodes ALWAYS_ALLOWED
│   └── services/        # ALL logic: cidr/, node_sync/, telegram_bot_handlers/, traffic/
├── backend/node_agent/  # VPN node agent (port 9100), X-Node-Key auth, fail-closed mTLS
├── backend/proxy_agent/ # RU proxy agent (port 9101), fail-open mTLS
├── backend/tests/       # ~210 pytest modules; conftest live-host write guards
├── frontend/            # Two Vite bundles: panel + Telegram Mini App (tg-mini.html)
├── scripts/             # Ops layer: nginx-common.sh (154-func SDK), deploy, installers
├── docs/                # Russian user manuals + PROJECT_MAP.md dev hub
├── deploy/nginx/        # nginx configs rendered from placeholder tokens
├── systemd/             # Unit templates rendered via scripts/systemd-unit-lib.sh
└── install.sh           # 2300-line orchestrator over scripts/*.sh, WIZ_* env contract
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| New endpoint | backend/app/routers/ + a service module | thin router, logic in services |
| New UI call | frontend/src/api/ | only via client.ts barrel; see frontend/AGENTS.md |
| Schema change | backend/app/database.py | az-db-migrations skill; no Alembic |
| Page/section UI change | docs/ + docs/nastrojki/ | az-docs-sync; update PROJECT_MAP.md tables |
| Release train | release/X.Y.Z -> one PR into main | az-checks gate (before PR only), az-release skill |
| VPN/host operations | LocalAdapter/RemoteAdapter via node_manager.get_adapter_for_node | az-host-boundaries skill |

## CODE MAP
| Symbol | Type | Location | Role |
|--------|------|----------|------|
| main.py app factory | bootstrap | backend/app/ | middleware order, migrations at startup, flock worker locks |
| database.py | migrations engine | backend/app/ | idempotent startup-only, no down-migrations |
| models.User / feature_guards | fan-in cores | backend/app/ | 148 / 77 importers - renames are cross-cutting |
| client.ts + http.ts apiFetch | API layer | frontend/src/api/ | 21 endpoint modules, 399 refs to apiFetch |
| types.ts (~240 types) | contract hub | frontend/src/ | 215 importers; changes ripple repo-wide |
| useNotifications | global toast | frontend/src/context/ | 202 refs |
| _API_PREFIX | runtime mount | backend/app/routers/ | panel may live under ACCESS_PATH; never literal /api |

## CONVENTIONS
- **Архитектура — не истина.** Часть решений в проекте могла быть выбрана неудачно. Если причина проблемы в самом устройстве, скажи об этом сразу и прямо: что не так, как правильно, сколько стоит переделка, стоит ли она того при нынешнем парке. Не ограничивайся заплаткой внутри старой схемы и не выдавай «так устроено» за довод. Прежде чем менять, посмотри в git и `docs/`, почему сделали так. Крупную переделку начинай только после согласия пользователя. LIVE PRODUCTION SERVER (в OVERVIEW) и раздел ANTI-PATTERNS — ограничения, а не архитектура: их меняет только пользователь.
- Free project with many user installs: this host is one atypical install, "works here" is not done. Fix in the repo and ship via install + CLI update + web update, never by hand on this host; check other OS/install types/scenarios/publish modes/old DBs/older node agents (az-all-installs skill).
- Thin routers; all logic in backend/app/services/. Frontend calls API only via frontend/src/api/client.ts.
- Routers mount with runtime _API_PREFIX; /api/nodes is ALWAYS_ALLOWED - self-checks feature toggles at handler level.
- Respect feature toggles + active node (FeatureModulesContext, NodeContext); UI read-only on HA replicas; panel admins work with their own node per tab (X-Work-Node-Id, 409 work_node_unavailable), everyone else with the panel-wide one (X-Expected-Node-Id, 409 active_node_changed).
- User-facing strings Russian, identifiers English; UI copy inline Russian, no i18n; server fields snake_case.
- Naive UTC datetimes; protocol literal openvpn|wireguard|amneziawg2.
- Node access ONLY via node_manager adapters; never hold a SQLite transaction across a node network call.
- Broad `except Exception` only with annotated `# noqa: BLE001` reason.
- Secrets: *.env chmod 600, never committed; agent keys only in *_agent.env via EnvironmentFile=, never systemd Environment= or argv.
- Tests are a cost, not a deliverable. Add one only when a regression could ship silently and a machine can check it: auth/security boundaries, migrations and storage formats, data loss, HA replication, counters/limits/periods, API fields and status codes. No test for copy or style tweaks, one-line fixes, or what typecheck/lint already catch. One test per bug, appended to the module's existing test file (never per-audit or per-wave files like test_*_audit_*.py); input variants are parametrize/it.each rows. Never pin Russian UI wording, docs or source text (no source greps, no mock echoes) - junk classes: programming skill references/testing/junk-classes.md. Schema fixture backend/tests/fixtures/schema_2_25_1.sql is frozen - never regenerate.
- Env-overridable test knobs in scripts (ENV_FILE, SYSTEMD_UNIT_DIR, ...) - do not hardcode paths over them.

## ANTI-PATTERNS (THIS PROJECT)
- Running build/deploy/systemd/nginx/migrations on this live host from a working session.
- Editing systemd/deploy templates per host - they are rendered from repo templates.
- Holding DB transactions across network calls; per-worker rate limiters are NOT global.
- Cloudflare origin lock via allow/deny - it uses a geo map (realip rewrites before access phase).
- Private names (_get_setting, node_sync/CIDR underscore helpers) are public API in practice - renames cross-cut.

## UNIQUE STYLES
- Two databases (main + cidr) with separate engines; CIDR pipeline keeps route budget + atomic artifacts.
- JWT in memory only (XSS-resistant), refresh-on-401 serialized via Web Locks; SSE uses short-lived stream tickets.
- Hand-written shadcn primitives in frontend/src/components/ui; atomic frontend build (dist.next + swap-build.mjs), check:bundle gate enforces neutral entry bundle.
- HA node_sync with shadow configs + flock locks; frontend proxy scripts expose exit-code/TSV contracts consumed by system_update.py / server_config.py.

## COMMANDS
```bash
backend/.venv/bin/ruff check backend/              # lint (py312, line 120), from repo root
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest tests/<file>
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest -m "not slow"   # or full suite
cd frontend && npm run typecheck && npm run lint && npm test
shellcheck -S warning -x install.sh scripts/*.sh
./scripts/run-shell-tests.sh                        # host-guarded (exit 97 on host mutation)
cd backend && .venv/bin/python -m compileall -q app node_agent   # compile check
```
CI runs Python 3.13 while ruff targets py312 - keep both valid. Full local gate = az-checks skill, before release->main PR only.

## AGENT TOOLING
MCP: github, graphify (code graph: query_graph/get_node; `graphify update .` to rebuild), shadcn, sqlite (read-only DBHub on live DBs), context7. Project skills: az-all-installs (every change), cli-toolbox, az-checks, az-release, az-host-boundaries, az-db-migrations, az-security-zones, az-docs-sync, az-install-sh - read them before related work instead of re-deriving here.

## NOTES
- install.sh is a thin orchestrator; hidden coupling to scripts/ function names - rename script functions only with tests.
- Panel may live under a URL subpath (ACCESS_PATH); frontend built with base './', CSP nonce placeholder %CSP_NONCE%, window.__PANEL_ACCESS_PATH__.

## HIERARCHY
```
./AGENTS.md
├── backend/AGENTS.md
│   ├── backend/app/AGENTS.md
│   │   ├── backend/app/routers/AGENTS.md
│   │   │   └── backend/app/routers/tg_mini/AGENTS.md
│   │   └── backend/app/services/AGENTS.md
│   │       ├── backend/app/services/cidr/AGENTS.md
│   │       ├── backend/app/services/node_sync/AGENTS.md
│   │       └── backend/app/services/telegram_bot_handlers/AGENTS.md
│   ├── backend/node_agent/AGENTS.md
│   ├── backend/proxy_agent/AGENTS.md
│   └── backend/tests/AGENTS.md
├── frontend/AGENTS.md
│   ├── frontend/src/api/AGENTS.md
│   ├── frontend/src/lib/AGENTS.md
│   ├── frontend/src/pages/AGENTS.md
│   ├── frontend/src/components/AGENTS.md
│   │   ├── frontend/src/components/ui/AGENTS.md
│   │   ├── frontend/src/components/settings/AGENTS.md
│   │   ├── frontend/src/components/users/AGENTS.md
│   │   └── frontend/src/components/routing/AGENTS.md
│   └── frontend/src/tg-mini/AGENTS.md
├── scripts/AGENTS.md
└── docs/AGENTS.md
    └── docs/nastrojki/AGENTS.md
```
