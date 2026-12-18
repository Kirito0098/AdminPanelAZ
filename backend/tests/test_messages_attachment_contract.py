"""attachment_url собирается с runtime API-префиксом (ACCESS_PATH), а не литералом /messages."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.routers import messages as admin_messages
from app.routers.tg_mini import messages as mini_messages


def _row(attachment_file_id: int | None):
    return SimpleNamespace(
        id=7,
        direction="in",
        admin_id=None,
        text="чек",
        created_at=datetime(2026, 12, 12, 10, 0, 0),
        read_by_admin_at=None,
        read_by_user_at=None,
        attachment_file_id=attachment_file_id,
    )


@pytest.mark.parametrize(
    ("access_path", "file_id", "expected"),
    [
        ("/az-panel", 5, "/az-panel/api/messages/3/7/attachment"),
        ("", 5, "/api/messages/3/7/attachment"),
        ("", None, None),
    ],
)
def test_admin_messages_attachment_url_uses_access_path(monkeypatch, access_path, file_id, expected):
    monkeypatch.setattr(
        admin_messages, "get_settings", lambda: SimpleNamespace(access_path=access_path)
    )
    monkeypatch.setattr(admin_messages.chat, "list_messages", lambda db, **kwargs: [_row(file_id)])

    rows = admin_messages.list_messages(3, limit=50, before_id=None, db=object(), _=None)

    assert rows[0].attachment_url == expected


def test_mini_app_attachment_url_uses_access_path(monkeypatch):
    monkeypatch.setattr(
        mini_messages, "settings", SimpleNamespace(access_path="/az-panel")
    )

    row = mini_messages._message_out(3, _row(9))

    assert row.attachment_url == "/az-panel/api/messages/3/7/attachment"
