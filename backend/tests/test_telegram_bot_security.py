"""Security section callbacks address an IP, not a list position (telegram-02-F6).

A position taken at render time pointed at another record once the list shifted (a second
admin removed an entry, a temp entry expired): the click removed or unbanned a foreign IP.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.models import UserRole
from app.services.telegram_bot_handlers import settings_backups as sb
from app.services.telegram_bot_handlers import settings_monitor as sm
from app.services.telegram_bot_handlers import settings_security as sec
from app.services.telegram_bot_handlers.settings_fsm import FieldKind

TEMP_A = {"ip": "10.0.0.1", "hours": 1}
TEMP_B = {"ip": "10.0.0.2", "hours": 2}
BAN_A = {"ip": "10.0.0.1"}
BAN_B = {"ip": "10.0.0.2"}


def _ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.user = SimpleNamespace(id=1, username="admin", role=UserRole.admin)
    ctx.telegram_user_id = "42"
    ctx.bot_token = "bot-token"
    ctx.chat_id = 777
    return ctx


def _callbacks(markup) -> list[str]:
    return [button["callback_data"] for row in markup["inline_keyboard"] for button in row]


def _temp_list_callbacks(temp_list: list[dict]) -> list[str]:
    edit = AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch(f"{sec.__name__}._require_admin_ctx", new=AsyncMock(return_value=True)))
        stack.enter_context(patch(f"{sec.__name__}._get_security", return_value={"temp_whitelist": temp_list}))
        stack.enter_context(patch(f"{sec.__name__}._send_or_edit", new=edit))
        asyncio.run(sec._show_temp_list(_ctx(), message_id=5))
    return _callbacks(edit.call_args.kwargs["markup"])


def _run(data: str, *, temp_list: list[dict], bans: list[dict]):
    remove = MagicMock()
    unban = MagicMock()
    send = AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch(f"{sec.__name__}._require_admin_ctx", new=AsyncMock(return_value=True)))
        stack.enter_context(patch(f"{sec.__name__}._get_security", return_value={"temp_whitelist": temp_list}))
        stack.enter_context(patch(f"{sec.__name__}._get_scanner_bans", return_value=list(bans)))
        stack.enter_context(patch(f"{sec.__name__}.send_message", new=send))
        stack.enter_context(patch(f"{sec.__name__}._send_or_edit", new=AsyncMock()))
        stack.enter_context(patch(f"{sec.__name__}._log_bot_action"))
        stack.enter_context(patch(f"{sec.__name__}._make_bot_request"))
        stack.enter_context(patch("app.routers.security.remove_temp_whitelist", remove))
        stack.enter_context(patch("app.routers.security.unban_scanner_ip", unban))
        asyncio.run(sec.handle_security_callback(_ctx(), data, message_id=5))
    return SimpleNamespace(remove=remove, unban=unban, send=send)


def test_temp_list_buttons_carry_the_ip():
    callbacks = _temp_list_callbacks([TEMP_A, TEMP_B])

    assert "st:sec:rm:10.0.0.1" in callbacks
    assert "st:sec:rm:10.0.0.2" in callbacks


def test_removal_targets_the_clicked_ip_after_the_list_shifts():
    callbacks = _temp_list_callbacks([TEMP_A, TEMP_B])
    clicked = next(cb for cb in callbacks if TEMP_B["ip"] in cb)

    result = _run(clicked, temp_list=[TEMP_B], bans=[])

    assert result.remove.call_count == 1
    assert result.remove.call_args.args[0] == "10.0.0.2"


def test_removal_of_a_vanished_entry_is_refused():
    result = _run("st:sec:rm:10.0.0.9", temp_list=[TEMP_A, TEMP_B], bans=[])

    result.remove.assert_not_called()
    assert "не найдена" in result.send.call_args.args[2]


def test_unban_targets_the_clicked_ip_after_the_list_shifts():
    result = _run("st:sec:unban:10.0.0.2", temp_list=[], bans=[BAN_B])

    result.unban.assert_called_once()
    assert result.unban.call_args.args[0].ip == "10.0.0.2"


def test_unban_of_a_vanished_ban_is_refused():
    result = _run("st:sec:unban:10.0.0.9", temp_list=[], bans=[BAN_A])

    result.unban.assert_not_called()
    assert "Бан не найден" in result.send.call_args.args[2]


def test_ipv6_callback_data_fits_the_telegram_limit():
    ipv6 = "2001:db8:85a3::8a2e:370:7334"

    callbacks = _temp_list_callbacks([{"ip": ipv6, "hours": 1}])

    target = next(cb for cb in callbacks if ipv6 in cb)
    assert len(target.encode()) <= 64


def test_every_settings_field_label_is_a_known_field_kind():
    assert set(sm._FIELD_LABELS) <= set(FieldKind.__args__)
    assert set(sb._FIELD_LABELS) <= set(FieldKind.__args__)
