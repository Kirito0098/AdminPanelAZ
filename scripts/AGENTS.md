# scripts — SERVER OPERATIONS LAYER

Installer helpers, nginx publishing, systemd installation, update/deploy, emergency CLIs, console menu, and the shell test harness. Everything here mutates the live host — never execute on the production server; test paths are listed at the bottom.

## LAYERS
| Layer | Files |
|-------|-------|
| Sourced libraries (never run directly) | `nginx-common.sh` (154 functions, the nginx SDK), `env-file.sh`, `env_defaults.sh`, `python-runtime.sh`, `node-runtime.sh`, `install-ui.sh`, `install-port-check.sh`, `install-reboot-check.sh`, `backend-health-check.sh`, `console-command.sh`, `lib-agent-key.sh`, `systemd-unit-lib.sh`, `systemd-exec-agent.sh`, `update-preview.sh` |
| Entry points | `install-wizard.sh`, `adminpanel-menu.sh` (symlinked as `adminpanelaz`), `nginx-setup.sh`/`-repair`/`-default-deny`/`-setup-portal`, `full-update.sh`, `uninstall.sh`, `panel-frontend-deploy.sh`, `ddns-update.sh`, `certbot-deploy-hook.sh` (copied call into `/etc/letsencrypt/renewal-hooks/deploy`), `disable-ip-whitelist.sh`, `host-guard-cmd.sh`, `systemd-exec-{panel,node,proxy}.sh`, `run-shell-tests.sh`, `site-diagnostics.sh` |
| Python CLIs (import `app.*` after `sys.path.insert(backend)`) | `backup-cli.py`, `disable-ip-whitelist.py`, `apply-scenario-preset.py`, `seed-admin-user.py`, `seed-wizard-db.py`, `sync-scenario-db.py`, `reset-password.py`, `site-diagnostics-cli.py` |

## CONVENTIONS
- Bash (not POSIX sh): `[[ ]]`, arrays, `set -euo pipefail` for executables; **sourced libraries deliberately omit it**. Root idiom: `ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"`.
- Per-module function namespaces (`nginx_`, `fu_`, `ui_`, `menu_`, `bhc_`, `ap_`, `dd_`) — new functions must join their module's namespace.
- All comments/user strings are Russian; log prefixes `[nginx-setup]`, `[firewall]`, errors `ОШИБКА:`/`ВНИМАНИЕ:`.
- Every knob is env-overridable so tests can redirect writes: `ENV_FILE`, `SYSTEMD_UNIT_DIR`, `ADMINPANELAZ_UNIT_ROOT`, `BHC_ENV_FILE`, `BHC_ACCESS_PATH` (health-probe prefix before .env has ACCESS_PATH), `ADMINPANELAZ_MENU_LINK`, `UP_FORMAT`.
- `.env` writes go through `env-file.sh` (`env_file_get/set`): last assignment wins, refuses newlines; secrets live only in `600` env files, never in systemd units or argv. `.env` flags are read by `env_file_bool` / `env_bool_is_true` (`true/1/yes/on`), not by ad-hoc case blocks.
- Nginx file edits go through the transaction API: `nginx_install_txn_remember[_contents]` → `nginx -t` → `commit`/`rollback`/`abort`. Never leave a broken site enabled.
- `update-preview.sh` runs in a subshell (global `UP_*` arrays); its `UP_FORMAT=tsv` output is a backend contract consumed by `app/services/server_config.py`.
- `panel-frontend-deploy.sh` exit codes are a contract: 3=no build, 4=channel unreachable, 1=verification failed; builds trusted only with `.build-info.json` commit match + `.sha256`.
- Python CLIs: `from __future__ import annotations`, `sys.path.insert(backend)` + `# noqa: E402`, argparse with `cmd_*` handlers, `raise SystemExit(main())`.

## ANTI-PATTERNS
- Never run library scripts directly (headers say so); installer helpers only via `sudo ./install.sh`.
- Never bypass the nginx transaction; never touch foreign vhosts or the stock `default` site.
- `full-update.sh` must not touch DB, `backend/.env`, `*_agent.env`, certificates, mTLS; failed backup/pip/frontend steps abort before restart.
- `refresh-systemd-units.sh` must not restart services — the caller does.
- Do not define `require_root`/`is_non_interactive`/`validate_port` in `nginx-common.sh` — they'd shadow install.sh versions; use `nginx_*`.
- Function-end `^}` shape is load-bearing: tests sed-extract functions as `/^fn() {/,/^}/p`.
- Do not duplicate installer logic in menu/full-update; menu never installs Node.

## TESTING (CI)
```bash
shellcheck -S warning -x install.sh scripts/*.sh
./scripts/run-shell-tests.sh                       # all scripts/test-*.sh, host-guarded
./scripts/run-shell-tests.sh scripts/test-env-file.sh   # single test
```
`host-guard-cmd.sh` is symlinked as `systemctl nginx iptables ipset ufw certbot apt-get sudo` for tests; non-read-only host calls exit 97. Tests never read the live `backend/.env` — set a temp `ENV_FILE`. Hand-rolled harness style: `ok()`/`bad()` counters, stubs on `$TMP/bin` PATH, `mktemp -d` + EXIT trap.
