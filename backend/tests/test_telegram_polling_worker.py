from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import telegram_polling_worker as pw
from app.services import telegram_settings_service as tss
from app.services.app_setting_store import _set_setting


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
    ("published_root", "saved_url", "expected"),
    [
        ("https://new.example/panel", "https://old.example/api/tg-mini", "https://new.example/panel/api/tg-mini"),
        (None, "https://saved.example/api/tg-mini", "https://saved.example/api/tg-mini"),
    ],
)
def test_polling_config_uses_published_root_or_saved_url(db, monkeypatch, published_root, saved_url, expected):
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_relay_node_ids", "1")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_mini_app_url", saved_url)
    db.commit()

    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(pw, "SessionLocal", factory)
    monkeypatch.setattr(pw, "_telegram_module_enabled", lambda: True)
    monkeypatch.setattr(tss, "resolve_published_url_root", lambda: published_root, raising=False)

    assert pw._polling_config() == ("tok", expected)
