# proxy_agent — RU PROXY NODE AGENT (port 9101)

Standalone FastAPI app under systemd `adminpanelaz-proxy`. Monitors the RU proxy and edits iptables DESTINATION rules only — it never installs or runs `proxy.sh` (module docstring + docs are explicit).

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| App/routes | `main.py` (280 lines) | `/proxy/status`, `/proxy/mappings`, `/health`; `app.version = PROXY_AGENT_VERSION` |
| DESTINATION logic | `iptables_dest.py` (270 lines) | `detect_proxy_destination`, `plan_destination_rewrite`, `apply_iptables_plan` (rollback on mid-plan failure), `invert_iptables_argv`, `rewrite_destination_rules`, `is_proxy_installed`, `AZ_PROXY_DPORTS` |
| Conntrack | `conntrack_maps.py` | `parse_conntrack_mappings` for `/proxy/mappings` |
| Config | `../proxy_agent.env.example` → `proxy_agent.env` (600) | |

## CONTRACT WITH THE PANEL
- `validate_destination_ip` is the ONLY agent function the panel imports (`app/routers/nodes.py:621,805`); changing its signature or semantics breaks the panel and `tests/test_proxy_agent_destination.py` (21 refs).
- `PROXY_AGENT_VERSION` (`__init__.py`, currently 1.1.0) feeds `/health` and docs version gates.

## CONVENTIONS
- Auth reuses the node header name `X-Node-Key` (deliberate, not `X-Proxy-Key`) with `secrets.compare_digest`; local `_validate_api_key_or_exit` exits (SystemExit) in prod on empty/default/<24-char keys.
- Allowlist middleware returns `JSONResponse(403)` directly (same `BaseHTTPMiddleware` rationale as node_agent).
- mTLS is fail-open: missing cert files return `{}` → plain HTTP. Asymmetry with the fail-closed node agent is intentional — do not "fix" either side without a task.
- iptables edits are `-D old` + `-A new` plans with best-effort rollback; rewrite must not corrupt prefix-neighbor IPs (pinned by tests); no live net/iptables in tests.

## ANTI-PATTERNS
- Never let this agent touch `proxy.sh` or anything beyond `iptables`/`iptables-save` subprocess calls.
- `iptables_dest.py` is regex heuristics over `iptables-save` text — correctness lives in `detect_proxy_destination`/`plan_destination_rewrite`; extend tests before changing the patterns.

## COMMANDS
```bash
cd backend && python -m proxy_agent.main          # port 9101
sudo systemctl {status,restart} adminpanelaz-proxy # live host only
cd backend && PYTHONPATH=. pytest tests/test_proxy_agent_destination.py -q
```
