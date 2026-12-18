from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import telegram_link
from app.services.telegram_bot_handlers.base import resolve_user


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


def test_inactive_account_is_not_bound_and_code_is_not_consumed(db):
    user = User(id=2, username="disabled", password_hash="x", role=UserRole.user, telegram_id=None, is_active=False)
    db.add(user)
    db.commit()
    code, _ttl = telegram_link.create_link_code(db, user)

    ok, message, bound = telegram_link.redeem_link_code(db, code, "795")

    assert (ok, bound) == (False, None)
    assert message
    db.refresh(user)
    assert user.telegram_id is None
    assert resolve_user(db, "795") is None
    stored = telegram_link._load_codes(db)
    assert len(stored) == 1

    user.is_active = True
    db.commit()
    ok2, message2, bound2 = telegram_link.redeem_link_code(db, code, "795")
    assert ok2 is True, message2
    assert bound2 is not None and bound2.id == user.id
