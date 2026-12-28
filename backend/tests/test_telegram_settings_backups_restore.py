"""Bot restore/delete buttons must target the archive the admin saw, not a list position."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models import UserRole
from app.services.telegram_bot_handlers import settings_backups as sb
from app.services.telegram_bot_handlers.ui import confirm_button

MOD = "app.services.telegram_bot_handlers.settings_backups"


def _entry(name: str, **kw):
    fields = {"components": ["db"], "node_name": None, "restore_node_id": None, **kw}
    return SimpleNamespace(file_name=name, size_bytes=2048, created_at="2026-09-26T10:00:00", **fields)


OLD = _entry("backup_20260925_100000.zip")
OLDER = _entry("backup_20260924_100000.zip")
NEW = _entry("backup_20260926_120000.zip")


def _ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.user = SimpleNamespace(id=1, username="admin", role=UserRole.admin)
    ctx.telegram_user_id = "42"
    ctx.bot_token = "bot-token"
    ctx.chat_id = 777
    return ctx


def _callbacks(markup) -> list[str]:
    return [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]


def _run(data: str, backups: list, *, restore_return=None, node=None):
    ctx = _ctx()
    ctx.db.get.return_value = node
    restore = MagicMock()
    if restore_return is not None:
        restore.return_value = restore_return
    delete = MagicMock()
    send = AsyncMock()
    edit = AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch(f"{MOD}._require_admin_ctx", new=AsyncMock(return_value=True)))
        stack.enter_context(patch(f"{MOD}._list_backups", return_value=backups))
        stack.enter_context(patch(f"{MOD}.send_message", new=send))
        stack.enter_context(patch(f"{MOD}._send_or_edit", new=edit))
        stack.enter_context(patch("app.services.backup_operations.restore_backup", new=restore))
        stack.enter_context(patch("app.services.backup_operations.delete_backup", new=delete))
        asyncio.run(sb.handle_backups_callback(ctx, data, message_id=5))
    return SimpleNamespace(restore=restore, delete=delete, send=send, edit=edit)


def _confirm_callback(action: str, entry, backups, *, node=None) -> str:
    list_cbs = _callbacks(sb._backup_list_keyboard(backups, page=0))
    idx = backups.index(entry)
    cfrm = [cb for cb in list_cbs if cb.startswith(f"st:bk:cfrm:{action}:")][idx]
    result = _run(cfrm, backups, node=node)
    return next(
        cb
        for cb in _callbacks(result.edit.call_args.kwargs["markup"])
        if cb.startswith(f"st:bk:do:{action}:")
    )


def test_restore_targets_confirmed_archive_after_list_shifts():
    do_rst = _confirm_callback("rst", OLD, [OLD, OLDER])

    result = _run(do_rst, [NEW, OLD, OLDER])

    result.restore.assert_called_once()
    assert result.restore.call_args.args[1].file_name == OLD.file_name


@pytest.mark.parametrize(
    ("restore_node_id", "node_id", "skipped"),
    [(7, 7, False), (None, None, True)],
)
def test_restore_sends_node_layers_only_to_the_node_named_in_the_question(restore_node_id, node_id, skipped):
    entry = _entry("a.tar.gz", components=["db", "configs"], node_name="berlin", restore_node_id=restore_node_id)
    node = SimpleNamespace(id=7, name="berlin")
    do_rst = _confirm_callback("rst", entry, [entry], node=node)

    request = _run(do_rst, [entry]).restore.call_args.args[1]

    assert (request.node_id, request.skip_node_layers) == (node_id, skipped)


def test_restore_button_works_only_once():
    do_rst = _confirm_callback("rst", OLD, [OLD, OLDER])

    assert _run(do_rst, [OLD, OLDER]).restore.call_count == 1
    assert _run(do_rst, [OLD, OLDER]).restore.call_count == 0


def test_restore_reports_overlay_warnings():
    do_rst = _confirm_callback("rst", OLD, [OLD, OLDER])

    result = _run(
        do_rst,
        [NEW, OLD, OLDER],
        restore_return=SimpleNamespace(
            detail={"warnings": ["Списки AntiZapret не восстановлены на VPN-узле: node offline"]}
        ),
    )

    message = result.send.call_args.args[2]
    assert "не всё применено" in message
    assert "Списки AntiZapret не восстановлены на VPN-узле: node offline" in message


def test_delete_targets_confirmed_archive_after_list_shifts():
    do_del = _confirm_callback("del", OLDER, [OLD, OLDER])

    result = _run(do_del, [NEW, OLD, OLDER])

    result.delete.assert_called_once()
    assert result.delete.call_args.args[0] == OLDER.file_name


def test_restore_of_vanished_archive_is_refused():
    do_rst = _confirm_callback("rst", OLD, [OLD, OLDER])

    result = _run(do_rst, [NEW, OLDER])

    result.restore.assert_not_called()
    assert "не найден" in result.send.call_args.args[2]


@pytest.mark.parametrize("data", ["st:bk:do:rst:0", "st:bk:do:del:1", "st:bk:do:rst:", "st:bk:do:rst:zz"])
def test_legacy_index_callbacks_do_nothing(data):
    confirm_button(_ctx(), "", data)
    result = _run(data, [OLD, OLDER])

    result.restore.assert_not_called()
    result.delete.assert_not_called()


def test_callback_data_fits_telegram_limit_for_long_names():
    long_entry = _entry("backup_" + "x" * 120 + ".zip")
    for cb in _callbacks(sb._backup_list_keyboard([long_entry], page=0)):
        assert len(cb.encode()) <= 64
    do_rst = _confirm_callback("rst", long_entry, [long_entry])
    assert len(do_rst.encode()) <= 64
