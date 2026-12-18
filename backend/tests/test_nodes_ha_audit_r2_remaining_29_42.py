"""Regression tests for nodes/HA audit r2: unlock code redemptions survive last node deletion."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    UnlockCode,
    UnlockCodeRedemption,
    User,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.services.node_manager import purge_node_related


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_owner_and_orphan_redemptions(db) -> tuple[Node, User, UnlockCode]:
    node = Node(
        name="only-node",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    owner = User(username="owner", password_hash="hash", role=UserRole.user, is_active=True)
    db.add_all([node, owner])
    db.commit()
    db.refresh(node)
    db.refresh(owner)
    code = UnlockCode(
        code="OWNER-LAST-01",
        grant_days=7,
        protocols='["openvpn"]',
        mode="multi",
        max_redemptions=5,
        redemption_count=1,
        allowed_client_names="[]",
    )
    db.add(code)
    db.commit()
    db.refresh(code)
    db.add_all(
        [
            UnlockCodeRedemption(
                code_id=code.id,
                user_id=owner.id,
                client_name="alice",
                node_id=node.id,
            ),
            UnlockCodeRedemption(
                code_id=code.id,
                user_id=None,
                client_name="bob",
                node_id=node.id,
            ),
        ]
    )
    db.commit()
    return node, owner, code


def test_purge_last_node_keeps_owner_redemption_and_drops_orphan(db):
    node, owner, code = _seed_owner_and_orphan_redemptions(db)

    purge_node_related(db, node.id)
    db.commit()

    rows = db.query(UnlockCodeRedemption).all()
    assert len(rows) == 1
    assert rows[0].user_id == owner.id
    assert rows[0].code_id == code.id
    assert rows[0].node_id is None


def test_owner_cannot_redeem_same_code_again_after_last_node_deleted(db):
    from app.services import unlock_codes

    node, owner, code = _seed_owner_and_orphan_redemptions(db)
    purge_node_related(db, node.id)
    db.delete(node)
    db.commit()

    new_node = Node(
        name="new-node",
        host="10.0.0.6",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(new_node)
    db.commit()
    db.refresh(new_node)
    db.add(
        VpnConfig(
            node_id=new_node.id,
            client_name="alice",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
        )
    )
    db.commit()

    with (
        patch.object(unlock_codes, "_require_unlock_codes_enabled", lambda: None),
        patch.object(unlock_codes, "_now", lambda: datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch.object(unlock_codes, "_policy_service_for_node", lambda _db, _node: MagicMock()),
    ):
        with pytest.raises(ValueError):
            unlock_codes.redeem_unlock_code(
                db,
                code=code.code,
                client_name="alice",
                node_id=new_node.id,
                user_id=owner.id,
            )


def test_serialize_unlock_code_handles_redemption_without_node(db):
    from app.services import unlock_codes

    node, _owner, code = _seed_owner_and_orphan_redemptions(db)
    purge_node_related(db, node.id)
    db.commit()
    db.expire_all()

    listed = unlock_codes.list_unlock_codes(db)
    assert len(listed) == 1
    redemptions = listed[0]["redemptions"]
    assert len(redemptions) == 1
    assert redemptions[0]["node_id"] is None
    assert redemptions[0]["node_name"] is None

    refreshed_code = db.get(UnlockCode, code.id)
    serialized = unlock_codes.serialize_unlock_code(refreshed_code)
    assert serialized["redemptions"][0]["node_name"] is None
