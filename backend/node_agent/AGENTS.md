# node_agent — VPN NODE AGENT (port 9100)

Standalone FastAPI app (`main.py`, ~160 routes) running on each VPN node under systemd `adminpanelaz-node`. Consumed over HTTP by the panel — a process boundary, not an import. It imports panel code (`app.models`, `app.services.*`), so it needs `PYTHONPATH=backend`: run `cd backend && python node_agent/main.py`. Never import it from panel code.

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| All logic | `main.py` | ~1580 lines, 161 `@app.*` routes: monitoring (`/server-monitor/*`), OpenVPN/WG/AWG2/Warper admin, backups, CIDR, mTLS provisioning, Telegram relay, self-update |
| Config | `../node_agent.env.example` → `node_agent.env` (600) | `NODE_AGENT_API_KEY`, `NODE_AGENT_MODE=dev|prod`, `NODE_AGENT_ALLOWED_IPS` |
| Surface | ~40 Pydantic request models (`OpenVpnClientRequest`, `ProfileFilesBatchRequest`, `Warper*`) | SSE streams (`/awg2/install/stream`, `/warper/updates/stream`) |

## CONVENTIONS
- Auth: `verify_api_key` compares `X-Node-Key` header with `secrets.compare_digest`; prod mode validates the key at import (`validate_node_agent_key(..., production=NODE_AGENT_MODE=="prod")`) and exits on default/short keys.
- IP allowlist is middleware (`NodeAgentIpAllowlistMiddleware`) returning `JSONResponse(403)` directly — `BaseHTTPMiddleware` turns a raised `HTTPException` into 500. Handles `::ffff:` and CIDR entries.
- mTLS is fail-closed: `_uvicorn_ssl_kwargs` calls `SystemExit` when `NODE_AGENT_MTLS_ENABLED=true` and any cert is missing — falling back to plain HTTP is forbidden (Russian message required).
- Blocking work (archives, restore, imports) goes through `asyncio.to_thread`; SSE endpoints stream with `media_type="text/event-stream"` and `X-Accel-Buffering: no`.
- Startup lifespan (`migrate_stale_systemd_units_on_startup`) is best-effort `try/except Exception: pass` — never let it block the agent.
- `detail` messages are Russian; domain errors map per type (`Awg2NotInstalledError`→409, `ValueError`→400, `RuntimeError`→500).

## ANTI-PATTERNS
- Global `NODE_AGENT_MTLS_ENABLED` in panel `.env` is DEPRECATED (legacy migration backfill only); mTLS is per-node (`nodes.mtls_enabled`) — see `SECURITY.md`.
- Never serve or write outside AntiZapret backup/profile paths; `../` traversal must fail with 4xx (tests pin this).
- Strict mTLS asymmetry with `proxy_agent` is intentional: this agent is internet-exposed.

## HOTSPOTS
`main.py` is the highest-churn file in the repo (~200 top-level defs, monitoring + VPN admin + backups + relay in one file) — batch related edits, run the 8 node-agent test files after touching it (`tests/test_node_agent_*.py`, `test_telegram_relay_agent.py`, `test_runtime_block_batch.py`, `test_openvpn_kill_validation.py`).

## COMMANDS
```bash
# running the agent (python node_agent/main.py, port 9100) acts on the live /root/antizapret - NOT on this host
cd backend && PYTHONPATH=. NODE_AGENT_MODE=dev .venv/bin/python -c "from node_agent.main import app"
cd backend && NODE_AGENT_MODE=dev PYTHONPATH=. .venv/bin/python -m pytest tests/test_node_agent_paths.py -q
cd backend && .venv/bin/python -m compileall -q node_agent   # CI compile gate
```
