# nastrojki — SETTINGS-SECTION USER DOCS (Russian)

12 settings pages + `README.md` index (visibility matrix + link table). `profil.md` (all roles), `polzovateli.md`, `bezopasnost.md`, `razdacha-konfigov.md`, `obsluzhivanie.md`, `set-i-publikaciya.md`, `rezervnye-kopii.md`, `monitoring-i-alerty.md`, `moduli.md`, `obnovleniya.md`, `perezapusk-i-peresborka.md`, `diagnostika.md`.

## CODE COUPLING
- `frontend/src/lib/docsUrls.ts` maps in-panel "Инструкция" buttons to `DOCS.*` keys → `nastrojki/<file>.md` on GitHub `main`. **Renaming a file 404s the panel link** — rename in all three places or don't rename.
- `README.md` here and `docs/README.md` link every subpage; repo-root `README.md` links 7; `CHANGELOG.md` cites paths — update all link tables on any page/link change.
- Section anchors are stable URLs (`#обновление-с-2251-до-2260`) — keep heading text when editing.

## CONVENTIONS
- Fixed skeleton in order: `# Title`, `## Зачем этот раздел`, `## Кто может пользоваться`, `## Как открыть`, `## Пошаговые сценарии` (numbered `###` steps), `## Частые вопросы`, `## Будьте осторожны`. `README.md` is an index-only deviation.
- Prose for non-technical admins: UI paths as bold labels (`**Настройки** → **Защита входа**`), server commands as inline code/fenced bash.
- Settings grouped into five UI groups (Личное, Доступ, VPN, Сервер, Панель) — keep README tables in sync.
- Version-specific migration notes are inline (e.g. `## Обновление с 2.25.1 до 2.26.0`).

## HOTSPOTS
`obnovleniya.md` (247) and `set-i-publikaciya.md` (270) — git update state machine, frontend build channel, Cloudflare/StatusOpenVPN/DDNS variants; highest edit risk, cross-linked from many pages. `bezopasnost.md` — densest env surface (`TRUSTED_PROXY_IPS`, `FORWARDED_ALLOW_IPS`, `UVICORN_WORKERS`, `AUTH_RATE_LIMIT_BACKEND`, `API_RATE_LIMIT_BACKEND`, `REDIS_URL`, `BACKEND_HOST`, `BEHIND_NGINX`, `SECRET_KEY`, `NODE_AGENT_API_KEY`, ipset names `aa_scanner_v4/v6`). `README.md` — single choke point for any link change.

## ANTI-PATTERNS (pinned prohibitions)
- `bezopasnost.md`: `TRUSTED_PROXY_IPS` takes exact IPs only, no CIDR, no client addresses (X-Forwarded-For spoofing); nginx re-publication/reset scripts reset `TRUSTED_PROXY_IPS`/`FORWARDED_ALLOW_IPS` to `127.0.0.1`; IP allowlist without a spare IP can lock you out (ban blocks SSH too); 2.26.0 must rotate `SECRET_KEY` when `BACKEND_HOST=0.0.0.0` + `BEHIND_NGINX=false`.
- `set-i-publikaciya.md`: panel domain must never be the AntiZapret domain; `nginx-repair.sh` keeps a foreign vhost when the panel is a subpath of it (re-integrates the panel snippet); it removes foreign vhosts only with `--drop-foreign-vhosts`.
- `obnovleniya.md`: `--update` never restarts (separate `--restart`); update aborts on detached HEAD/missing upstream/unpushed commits; never `git reset --hard` onto `main` when the server tracks another branch; never run `install.sh` after a partially failed pip step.
- `perezapusk-i-peresborka.md`: update and frontend rebuild must never run concurrently; rebuild does not pull code.
- Retention/restore/reset operations are irreversible — pages must keep saying so; `profil.md` password change kills all other sessions.

## OPERATOR COMMANDS QUOTED IN THESE PAGES (doc content - agents must NOT run them on this live host)
```bash
sudo systemctl restart adminpanelaz              # apply .env / SECRET_KEY / scenario change
sudo systemctl restart adminpanelaz-node         # after NODE_AGENT_API_KEY rotation
sudo adminpanelaz                                # menu (--update, --restart)
sudo ./scripts/site-diagnostics.sh               # diagnostics page CLI
sudo ./scripts/nginx-default-deny.sh --check|--apply
sudo ./scripts/disable-ip-whitelist.sh disable|add-ip IP|status   # emergency lockout escape
sudo ./scripts/ddns-update.sh update|status|install-timer
```
