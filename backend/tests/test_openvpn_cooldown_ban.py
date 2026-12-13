"""Дисконнект-кулдаун — строка политики со сроком, а не карта в памяти.

Раньше бан «на N секунд/минут» жил только в памяти процесса: рестарт панели внутри
окна оставлял имя в `banned_clients` навсегда, а повторный бан того же клиента
снимался старым таймером досрочно. Теперь срок лежит в
`openvpn_access_policy.cooldown_until`, снимает его любой пересчёт политик
(`reconcile_openvpn*`), а точечное снятие сверяет ожидаемый срок.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, OpenVpnAccessPolicy
from app.services.access_policy import (
    AccessPolicyService,
    clear_cooldown_ban,
    is_cooldown_ban_active,
    register_cooldown_ban,
)


def _naive_utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()


@pytest.fixture()
def db(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def _node(db) -> Node:
    node = Node(
        name="primary",
        host="127.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _svc(db, node, banned_content: str, tmp_path) -> tuple[AccessPolicyService, MagicMock]:
    adapter = MagicMock()
    adapter.read_config_file.return_value = banned_content
    svc = AccessPolicyService(
        db,
        antizapret_path=tmp_path / "antizapret",
        node_id=node.id,
        node_name=node.name,
        adapter=adapter,
    )
    return svc, adapter


def _policy_row(db, node, name: str = "mira") -> OpenVpnAccessPolicy:
    db.expire_all()
    return db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name=name).one()


def test_cooldown_survives_a_new_session_and_bans_the_name(db, tmp_path):
    node = _node(db)
    register_cooldown_ban(db, node.id, "mira", 60)

    svc, adapter = _svc(db, node, "", tmp_path)
    svc.reconcile_openvpn("mira")

    assert adapter.write_config_file.call_count == 1
    assert adapter.write_config_file.call_args.args == ("banned_clients", "mira\n")
    assert is_cooldown_ban_active(_policy_row(db, node)) is True


def test_expired_cooldown_is_lifted_by_the_reconcile_tick(db, tmp_path):
    node = _node(db)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="mira",
            cooldown_until=_naive_utcnow() - timedelta(seconds=1),
        )
    )
    db.commit()

    svc, adapter = _svc(db, node, "mira\n", tmp_path)
    svc.reconcile_openvpn("mira")

    assert adapter.write_config_file.call_count == 1
    assert adapter.write_config_file.call_args.args == ("banned_clients", "")
    assert _policy_row(db, node).cooldown_until is None


def test_clear_with_a_stale_expiry_keeps_the_newer_ban(db):
    node = _node(db)
    first = register_cooldown_ban(db, node.id, "mira", 60)
    second = register_cooldown_ban(db, node.id, "mira", 600)
    assert second > first

    assert clear_cooldown_ban(db, node.id, "mira", expected_expiry=first) is False
    assert is_cooldown_ban_active(_policy_row(db, node)) is True

    assert clear_cooldown_ban(db, node.id, "mira", expected_expiry=second) is True
    assert is_cooldown_ban_active(_policy_row(db, node)) is False


def test_clear_without_expectation_removes_the_row_marker(db):
    node = _node(db)
    register_cooldown_ban(db, node.id, "mira", 60)

    assert clear_cooldown_ban(db, node.id, "mira") is True
    assert _policy_row(db, node).cooldown_until is None
