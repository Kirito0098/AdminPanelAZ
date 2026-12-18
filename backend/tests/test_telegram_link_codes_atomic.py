from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import User, UserRole
from app.services import telegram_link


def test_concurrent_create_link_codes_do_not_overwrite_each_other(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'panel.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    setup = factory()
    setup.add_all(
        [
            User(username="one", password_hash="x", role=UserRole.user, is_active=True),
            User(username="two", password_hash="x", role=UserRole.user, is_active=True),
        ]
    )
    setup.commit()
    user_ids = [row.id for row in setup.query(User).order_by(User.id).all()]
    setup.close()

    original_load = telegram_link._load_codes
    barrier = threading.Barrier(2, timeout=5)

    def slow_load(db):
        codes = original_load(db)
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        time.sleep(0.02)
        return codes

    monkeypatch.setattr(telegram_link, "_load_codes", slow_load)
    results: list[str] = []
    errors: list[BaseException] = []

    def worker(user_id: int) -> None:
        db = factory()
        try:
            user = db.get(User, user_id)
            code, _ttl = telegram_link.create_link_code(db, user)
            results.append(code)
        except BaseException as exc:
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(user_id,)) for user_id in user_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors, errors
    db = factory()
    try:
        stored = telegram_link._load_codes(db)
    finally:
        db.close()
        engine.dispose()
    assert len(results) == 2
    assert len(stored) == 2, stored
