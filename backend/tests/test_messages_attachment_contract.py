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


def test_file_reply_is_private_and_survives_telegram_failure(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from app.auth import create_tg_mini_token, require_admin
    from app.database import Base, get_db
    from app.models import AppSetting, User, UserMessage, UserMessageAttachment, UserRole
    from app.services import message_attachments as files

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(conn)
    with Session(engine, autoflush=False) as db:
        admin = User(username="root", password_hash="x", role=UserRole.admin)
        owner = User(username="owner", password_hash="x", role=UserRole.user, telegram_id="101")
        other = User(username="other", password_hash="x", role=UserRole.user, telegram_id="102")
        db.add_all([admin, owner, other, AppSetting(key="telegram_bot_token", value="fake")])
        db.flush()
        target = UserMessage(user_id=owner.id, direction="in", text="Hello")
        db.add(target)
        db.commit()

        app = FastAPI()
        app.include_router(admin_messages.router, prefix="/api")
        app.include_router(mini_messages.router, prefix="/api/tg-mini")
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[require_admin] = lambda: admin
        features = SimpleNamespace(is_enabled=lambda key: True)
        monkeypatch.setattr(mini_messages, "get_feature_service", lambda: features)
        monkeypatch.setattr(files, "get_feature_service", lambda: features)
        monkeypatch.setattr(admin_messages, "get_settings", lambda: SimpleNamespace(access_path=""))
        calls = []

        def post(_token, method, **kwargs):
            calls.append((method, kwargs["data"]["chat_id"], kwargs["files"]["document"], db.in_transaction()))
            return {"ok": False, "error_code": 403}

        monkeypatch.setattr(files.telegram_transport, "bot_api_post_sync", post)

        def headers(person):
            token = create_tg_mini_token(person.username, person.telegram_id, user_id=person.id)
            return {"Authorization": f"Bearer {token}"}

        with TestClient(app) as client:
            prefix = f"/api/messages/{owner.id}"
            data = {"reply_to_id": target.id, "text": "Hi"}
            upload = {"file": ("../sample.html", b"<html>", "image/png")}
            assert client.post(f"/api/messages/{other.id}/file", files=upload, data=data).status_code == 404
            assert client.post(f"{prefix}/file", files={"file": ("a", b"")}).status_code == 422
            oversized = {"file": ("a", b"a" * (files.MAX_BYTES + 1))}
            assert client.post(f"{prefix}/file", files=oversized).status_code == 413
            sent = client.post(f"{prefix}/file", files=upload, data=data)
            assert sent.status_code == 200, sent.text
            assert sent.json()["delivered"] is False
            msg = sent.json()["message"]
            assert msg["reply_text"] == target.text and msg["attachment_name"] == "sample.html"
            assert calls == [("sendDocument", "101", ("sample.html", b"<html>", "application/octet-stream"), False)]
            url = msg["attachment_url"]
            assert client.get(url).status_code == 401
            assert client.get(url, headers=headers(other)).status_code == 404
            forged = f"/api/messages/{other.id}/{msg['id']}/attachment"
            assert client.get(forged, headers=headers(other)).status_code == 404
            feed = client.get("/api/tg-mini/me/messages", headers=headers(owner)).json()
            assert feed[-1]["attachment_name"] == "sample.html"
            download = client.get(url, headers=headers(owner))
            assert download.content == b"<html>"
            assert download.headers["Content-Disposition"].startswith("attachment;")
            assert download.headers["X-Content-Type-Options"] == "nosniff"
            db.query(UserMessage).filter_by(id=msg["id"]).delete()
            db.commit()
            assert not db.query(UserMessageAttachment).count()
    engine.dispose()
