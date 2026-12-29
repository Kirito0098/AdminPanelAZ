# docs — ADMINISTRATOR & DEVELOPER MANUALS (Russian)

Russian GFM manuals. `docs/README.md` is the user-guide index; `docs/PROJECT_MAP.md` is the developer hub (architecture, routers, services, models, workers, UI↔doc↔component tables — update its tables with every feature change). Settings-section docs live in `nastrojki/` (own file).

## WHERE TO LOOK
| Topic | File |
|-------|------|
| AZ routing flags, WARP modes, Buffer Guard, apply paths | `antizapret-config.md` |
| AZ-AWG2 install, obfuscation, HA crypto-sync | `awg2.md` |
| Proxy scheme, DESTINATION, NOC mapping | `proxy-nodes.md` |
| Nodes: transport, mTLS, key rotation, allowlist | `uzly.md` |
| HA / sync groups, Push full, replication matrix | `NodeSync.md` |
| Subscriptions, portals, unlock codes | `podpiska.md` |
| Telegram bot/Mini App/webhook, backups | `Telegram.md` |
| SSH tunnel transport | `node-ssh-transport.md` |
| File editor groups + per-file apply semantics | `edit-files.md` |
| Traffic tab, periods, HA sums | `traffic-monitoring.md` |
| Observability (connections, services, NOC) | `monitoring.md` |
| Logs / server-monitor tabs | `logs.md`, `server-monitor.md` |
| Proxy agent install on RU VPS | `proxy-agent.md` |
| AZ-WARP modes, sing-box, DNS patch | `warper.md` |
| Local GeoLite2 in `backend/data/geoip/` | `GeoIP.md` |
| CIDR pipeline, route budget, rollback | `routing-cidr.md` |
| Clients/configs UI, CSV import | `konfiguracii.md` |
| Point-in-time audits (cite `file:line`, partly superseded) | `code-review-2026-09.md`, `dead-code-audit-2.27.2.md` |

## CONVENTIONS
- **Docs are product contracts and ship with code**: any UI, route, setting or feature change updates the matching Russian doc + `docs/README.md` index + `PROJECT_MAP.md` tables in the same change (az-docs-sync).
- Fixed page skeleton: title → (blockquote redirect note) → `Зачем эта страница` → `Кто может пользоваться` (role table) → `Как открыть` → scenarios → `Частые вопросы` → `Будьте осторожны` → footer `[← Все руководства](README.md)`.
- Filenames: user docs Russian transliteration (`uzly.md`, `podpiska.md`), developer docs English (`PROJECT_MAP.md`, `NodeSync.md`).
- Cross-doc links use GitHub's own heading anchors (`#текст-заголовка`; GitHub does not support `{#…}`) — heading text is a stable URL; `frontend/src/lib/docsUrls.ts` links some docs into the UI.
- Domain spelling: `WG/AWG 1.5`, `AWG 2.0`/`amneziawg2`, `AZ-WARP`, `AZ-AWG2`; "активный узел" in the panel = the node opened in this tab (`X-Work-Node-Id`), "основной узел для пользователей" = the panel-wide one for users, bot and Mini App (`X-Expected-Node-Id`); HA primary is "основной узел HA-группы".
- Node-agent behavior is version-gated in prose (e.g. "agent ≥ 1.15.0") — update gates when the agent gains features.

## ANTI-PATTERNS (operator prohibitions documented here — do not regress or "simplify")
- Panel never installs or runs `proxy.sh`; it never edits AntiZapret upstream files (`setup`, `download/*ips.txt`, `doall.sh`) — only executes `doall.sh`.
- Never edit on a replica (create/delete/renew/block, routing, lists → 403); edits on primary only; `sync_mode=auto` replicates, `manual_full` needs Push full.
- Never enable `OPENVPN_BACKUP_TCP` while the panel publishes HTTPS on 443.
- Agent ports: 9100 = node, 9101 = proxy; never expose them publicly (allowlist is second line, not first).
- SSH→mTLS transition direct is forbidden; only via HTTP preflight.
- Do not use subnets `198.18.0.0/15` or `172.16.0.0/12` for AZ-WARP; default `10.224.0.0/16`.
- `custom-ips.txt` lines starting with `!` are file-only — never imported to DB.
- Review doc bans to not reintroduce: path-join SPA serving, leftmost `X-Forwarded-For` trust, API keys in `Environment=`/curl argv, unvalidated archive extraction, `npm install` instead of `npm ci`, `git reset --hard` onto another branch.
