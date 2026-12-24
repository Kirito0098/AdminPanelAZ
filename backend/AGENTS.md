# backend — PANEL BACKEND

FastAPI panel (uvicorn, systemd `adminpanelaz`), two standalone agent apps, and the pytest suite. Runs from `backend/` with `PYTHONPATH=.`. `backend/app` and the agents/tests below are documented separately.

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Env contract | `.env.example` (141 lines), `node_agent.env.example`, `proxy_agent.env.example` | Real `.env`/`*_agent.env` are `chmod 600`, never committed |
| Lint config | `ruff.toml` | Intentionally soft starter ruleset: `E,F,I`, ignores E501/E402/F401/F811/F841/I001, line-length 120 |
| Test config | `pytest.ini` | Defines `slow` marker (opt-in per file, ~37s of ~72s full suite) |
| Bandit | `bandit.yaml` | Skips B310 (controlled HTTPS downloads), B104 (agents bind `0.0.0.0` by design), B608 (migration DDL with code-constant table names) — documented, not accidental |
| Deps | `requirements.txt`, `requirements-dev.txt` | Runtime: exact `==` pins (required); dev tools: ranges |
| Env write guard | `.env.lock` | `flock` serializes `.env` writers |

## CONVENTIONS
- Run everything from `backend/` with `PYTHONPATH=.`: `pytest tests/`, `python -m uvicorn app.main:app` (not on this host: default DB is the live `data/adminpanel.db`, port 8000 is the live panel), agent runs (`node_agent/main.py` imports `app.*` — module path is `node_agent.main`, needs the parent on `sys.path`).
- CI runs Python 3.13; `ruff.toml` targets py312 — keep both happy.
- `.env.example` files are the deployment interface: install scripts create the real env files from them and regenerate secrets with `openssl rand -hex 32`.
- Bandit scope is `backend/app backend/node_agent`; `proxy_agent` is exercised by pytest but not by the bandit/compileall steps.
- Lint gate (CI): `ruff check backend/ --output-format=github`; compile gate: `python -m compileall -q backend/app backend/node_agent`.

## ANTI-PATTERNS
- Never commit `*.env`, `backend/data/`, `*.db`, `*.crt/*.key/*.pem`, `frontend/dist`, `.runtime/` — `.gitignore` enforces; never weaken it.
- Never write live `.env`/`*_agent.env` or `/etc`, `/root/antizapret` from tests — `tests/conftest.py` autouse guards raise `AssertionError`.
- Do not run `install.sh`, `scripts/*.sh`, `systemctl` or nginx from a dev session: this checkout is the LIVE production server.
- Do not validate API keys with anything but `secrets.compare_digest` in agents.

## NOTES
- Import smoke for the whole chain: `PYTHONPATH=. python -c "from app.main import app"` with `NODE_AGENT_MODE=dev` (a broken import anywhere yields nginx 502 in prod).
- Demo data for the proxy↔HA ownership UI: `scripts/seed_proxy_link_demo.py [--cleanup]` writes to the configured DB - dev machines only, never on this live host.
- Dev deps install: `pip install -r requirements-dev.txt`; audit: `pip-audit -r requirements.txt --ignore-vuln PYSEC-2026-4146 --ignore-vuln CVE-2026-137940` (documented ignores, review on each bump).
