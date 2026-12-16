from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import User, UserRole
from app.services import bulk_user_nodes_notify
from app.services.bulk_user_nodes import BulkUserNodeResult


def _setup(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'bulk-notify.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    user = User(
        username="alice",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        telegram_id="111",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return engine, factory, db, user


def _result(*, created: int = 1) -> BulkUserNodeResult:
    return BulkUserNodeResult(
        user_id=1, username="alice", status="ok", created=created
    )


def test_banner_is_saved_in_own_session_and_committed(tmp_path):
    engine, factory, db, user = _setup(tmp_path)
    user.telegram_id = None
    db.commit()
    try:
        status = bulk_user_nodes_notify.maybe_notify_after_user(
            enabled=True,
            user=user,
            result=_result(),
            action="add",
            node_label="RU-2",
            db=db,
        )
        other = factory()
        try:
            fresh = other.get(User, user.id)
            assert status == "no_telegram"
            assert fresh.portal_banner_text is not None
            assert "Добавлен новый сервер RU-2" in fresh.portal_banner_text
        finally:
            other.close()
    finally:
        db.close()
        engine.dispose()


def test_telegram_disabled_sets_portal_banner_and_separate_status(tmp_path, monkeypatch):
    engine, factory, db, user = _setup(tmp_path)
    monkeypatch.setattr(
        bulk_user_nodes_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: False),
    )
    try:
        status = bulk_user_nodes_notify.maybe_notify_after_user(
            enabled=True,
            user=user,
            result=_result(),
            action="add",
            node_label="RU-2",
            bot_token="token",
            db=db,
        )
        other = factory()
        try:
            fresh = other.get(User, user.id)
            assert status == "telegram_disabled"
            assert fresh.portal_banner_text is not None
        finally:
            other.close()
    finally:
        db.close()
        engine.dispose()


def test_send_error_falls_back_to_portal_banner(tmp_path, monkeypatch):
    engine, factory, db, user = _setup(tmp_path)
    monkeypatch.setattr(
        bulk_user_nodes_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    monkeypatch.setattr(
        bulk_user_nodes_notify, "send_bulk_user_notify", lambda **_kwargs: "error"
    )
    throttle = SimpleNamespace(send=lambda sender: sender())
    try:
        status = bulk_user_nodes_notify.maybe_notify_after_user(
            enabled=True,
            user=user,
            result=_result(),
            action="add",
            node_label="RU-2",
            bot_token="token",
            throttle=throttle,
            db=db,
        )
        other = factory()
        try:
            fresh = other.get(User, user.id)
            assert status == "error"
            assert fresh.portal_banner_text is not None
        finally:
            other.close()
    finally:
        db.close()
        engine.dispose()


def test_portal_banner_commit_false_leaves_transaction_to_caller(tmp_path):
    engine, factory, db, user = _setup(tmp_path)
    try:
        changed = bulk_user_nodes_notify.set_portal_banner(db, user, "banner", commit=False)
        assert changed is user
        db.rollback()
        other = factory()
        try:
            assert other.get(User, user.id).portal_banner_text is None
        finally:
            other.close()
    finally:
        db.close()
        engine.dispose()
