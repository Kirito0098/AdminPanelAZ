from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import telegram_module
from app.services.app_setting_store import _get_setting, _set_setting


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize(
    ("token", "delete_result", "expected_deleted"),
    [
        ("123:token", (False, "network down"), False),
        ("123:token", (True, ""), True),
        ("", None, True),
    ],
)
def test_shutdown_telegram_integration(db, monkeypatch, token, delete_result, expected_deleted):
    _set_setting(db, "telegram_bot_token", token)
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_notify_enabled", "true")
    _set_setting(db, "backup_telegram_enabled", "true")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    db.commit()
    calls: list[str] = []

    def fake_delete(value: str):
        calls.append(value)
        return delete_result

    monkeypatch.setattr(telegram_module, "delete_webhook_sync", fake_delete)

    result = telegram_module.shutdown_telegram_integration(db)

    assert result["webhook_deleted"] is expected_deleted
    assert bool(_get_setting(db, "telegram_webhook_set_at")) is not expected_deleted
    assert _get_setting(db, "telegram_bot_interactive_enabled") == "true"
    assert _get_setting(db, "telegram_notify_enabled") == "true"
    assert _get_setting(db, "backup_telegram_enabled") == "true"
    assert calls == ([] if token == "" else [token])
