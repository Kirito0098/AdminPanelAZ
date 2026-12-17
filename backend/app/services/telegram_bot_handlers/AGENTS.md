# TELEGRAM BOT HANDLERS KNOWLEDGE BASE

Bot UX layer: 28 handler modules dispatched by `telegram_bot.py` (update parsing). Siblings in the same domain: `../telegram_widgets/` (DB-backed interactive cards: hub, portal, access_request), `../traffic/` (collection/maintenance), `../telegram_bot_i18n.py` (all user strings).

## WHERE TO LOOK
| Task | Module(s) |
|---|---|
| Menu routing / guest+admin split | `menu.py`, `base.py` (`BotContext`, keyboards) |
| Configs / nodes cards | `configs.py`, `ui.py` |
| Settings tree + text-input FSM | `settings.py` + 7 `settings_*.py` (`settings_fsm`) |
| Unlock codes redeem flow | `unlock_codes.py` + `unlock_codes_fsm` |
| Access requests / payments | `access_requests.py` (`handle_request_*`) |
| Admin chat / inline queries | `chat.py`, `inline.py` |
| Traffic screens | `traffic.py` (uses `../traffic/` package) |

## CONVENTIONS
- Handler entry points are `handle_*` coroutines; `menu.py::_dispatch_action` maps action strings to handlers. `_ADMIN_ACTIONS` / `_GUEST_ACTIONS` split roles.
- Handlers take `ctx: BotContext` (from `base.py`: db, bot_token, chat_id, user, settings snapshot) and use `send_or_edit` to mutate one message.
- Callback data is colon-delimited, prefixed: `nav:*`, `st:*` (settings tree), `cfg:*`, `cfgg:<id>:<group>`, `cfgf:<id>:<index>`.
- ALL user-facing strings via `app.services.telegram_bot_i18n as i18n`; no inline Russian UI literals (some admin-only confirmations excepted).
- Lazy imports inside handler functions are the norm (circular deps / startup weight).
- FSM state (`settings_fsm`, `unlock_codes_fsm`) persists via `app.services.shared_state` with namespaces + TTL — NOT in-memory dicts (multi-worker uvicorn).

## ANTI-PATTERNS (THIS PROJECT)
- Never trust widget queries from group chats or foreign users: `resolve_card` checks private chat, `chat.id == from.id`, and matching `telegram_id`.
- Widgets are DB-backed `TelegramWidget` rows keyed `(chat_id, message_id)`; mutable state is JSON in `chat_data`/`last_state` — do not regenerate hub HTML per state, only via chatData.
- Widget/callback errors must degrade, not raise: annotated `# noqa: BLE001` blocks answer `{"e":"error"}`.
- Never send a text screen for `nav:traffic` — it must open the hub view first (`menu.py`).
- Do not treat `-awg` as AmneziaWG2: `-awg2` is checked first (`traffic/collector.py`).

## HOTSPOTS
`telegram_widgets/hub.py` 1042 (HTML/CSS/JS template + `_view_allowed` matrix), `configs.py` 798 (callback parsing + pagination), `settings.py` 870 (branch tree + text FSM), `../traffic/maintenance.py` 713 (bulk rebuilds), `../traffic/collector.py` 624.

## COMMANDS
```bash
cd backend && uv run pytest tests/test_telegram_*.py -q
uv run pytest tests/test_telegram_hub.py tests/test_telegram_widgets_dispatch.py -q
uv run ruff check app/services/telegram_bot_handlers app/services/telegram_widgets app/services/traffic
```
