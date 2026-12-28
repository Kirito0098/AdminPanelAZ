"""Client create/delete compensate a failed DB commit and tolerate a missing node client (services-04-F14).

``provision_config`` created the client on the node and then committed the row: a failed commit
(or the SQLite busy timeout) left an unmanaged client on the node, and retrying hit «Конфигурация
уже существует». ``deprovision_config`` deleted the client on the node and then committed the
delete: a failed commit left a row whose profile download were broken, and a client that an earlier
partial delete already removed made every retry fail.
"""

from __future__ import annotations


import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserRole, VpnConfig, VpnType
from app.services import config_provisioning


class FakeNode:
    """Stateful stand-in for the node: creating an existing client fails like the real agent."""

    def __init__(self) -> None:
        self.clients: set[str] = set()
        self.missing_delete_message = "Клиент не найден"

    def list_wireguard_clients(self) -> list[str]:
        return sorted(self.clients)

    def add_wireguard_client(self, client_name: str) -> str:
        if client_name in self.clients:
            raise HTTPException(status_code=400, detail="Конфигурация уже существует")
        self.clients.add(client_name)
        return "ok"

    def delete_wireguard_client(self, client_name: str) -> str:
        if client_name not in self.clients:
            raise HTTPException(
                status_code=404,
                detail={"code": "node_error", "message": self.missing_delete_message, "hint": ""},
            )
        self.clients.remove(client_name)
        return "ok"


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


@pytest.fixture()
def setup(db, monkeypatch):
    node = Node(
        name="Германия",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    owner = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([node, owner, admin])
    db.commit()
    db.refresh(node)
    db.refresh(owner)
    db.refresh(admin)

    adapter = FakeNode()
    monkeypatch.setattr(config_provisioning, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(config_provisioning, "require_vpn_type", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(config_provisioning, "enforce_can_create_vpn_type", lambda *_args, **_kwargs: None)
    return node, owner, admin, adapter


def _failing_commit(db, *, failures: int = 1):
    real_commit = db.commit
    state = {"failures": failures}

    def _commit():
        if state["failures"]:
            state["failures"] -= 1
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        real_commit()

    return _commit, state


def _provision(db, node, owner, admin):
    return config_provisioning.provision_config(
        db,
        node=node,
        client_name="ivanov",
        vpn_type=VpnType.wireguard,
        owner=owner,
        actor=admin,
        notify=False,
    )


def test_failed_commit_removes_the_just_created_client(db, setup):
    node, owner, admin, adapter = setup
    db.commit, state = _failing_commit(db)

    with pytest.raises(HTTPException) as exc_info:
        _provision(db, node, owner, admin)

    assert exc_info.value.status_code == 500
    assert adapter.clients == set()
    assert db.query(VpnConfig).count() == 0

    db.commit, state = _failing_commit(db, failures=0)
    config, _, _ = _provision(db, node, owner, admin)

    assert config.client_name == "ivanov"
    assert adapter.clients == {"ivanov"}
    assert db.query(VpnConfig).count() == 1


@pytest.mark.parametrize("actor_role", [UserRole.admin, UserRole.user])
def test_client_that_only_the_node_knows_is_not_taken_over(db, setup, actor_role):
    node, owner, admin, adapter = setup
    adapter.clients.add("Ivanov")
    actor = admin if actor_role == UserRole.admin else owner

    with pytest.raises(ValueError):
        _provision(db, node, owner, actor)

    assert adapter.clients == {"Ivanov"}
    assert db.query(VpnConfig).count() == 0


def test_client_saved_by_a_parallel_request_survives_the_rollback(db, setup):
    node, owner, admin, adapter = setup

    def _add_while_another_request_saves(client_name):
        adapter.clients.add(client_name)
        db.add(VpnConfig(node_id=node.id, client_name=client_name, vpn_type=VpnType.wireguard, owner_id=admin.id))
        db.commit()

    adapter.add_wireguard_client = _add_while_another_request_saves

    with pytest.raises(ValueError):
        _provision(db, node, owner, admin)

    assert adapter.clients == {"ivanov"}
    assert db.query(VpnConfig).one().owner_id == admin.id


def test_client_left_by_a_timed_out_creation_is_removed(db, setup):
    node, owner, admin, adapter = setup

    def _created_but_timed_out(client_name):
        adapter.clients.add(client_name)
        raise HTTPException(status_code=504, detail="timeout")

    adapter.add_wireguard_client = _created_but_timed_out

    with pytest.raises(HTTPException):
        _provision(db, node, owner, admin)

    assert adapter.clients == set()


def test_deprovision_treats_missing_node_client_as_deleted(db, setup):
    node, owner, admin, adapter = setup
    config, _, _ = _provision(db, node, owner, admin)
    adapter.clients.clear()

    config_provisioning.deprovision_config(db, config=config, actor_username=admin.username, notify=False)

    assert db.query(VpnConfig).count() == 0


def test_deprovision_commit_failure_reports_and_retry_converges(db, setup):
    node, owner, admin, adapter = setup
    config, _, _ = _provision(db, node, owner, admin)

    db.commit, state = _failing_commit(db)

    with pytest.raises(HTTPException) as exc_info:
        config_provisioning.deprovision_config(db, config=config, actor_username=admin.username, notify=False)

    assert exc_info.value.status_code == 500
    assert adapter.clients == set()
    assert db.query(VpnConfig).count() == 1

    db.commit, state = _failing_commit(db, failures=0)
    config = db.query(VpnConfig).one()
    config_provisioning.deprovision_config(db, config=config, actor_username=admin.username, notify=False)

    assert db.query(VpnConfig).count() == 0


def test_unreachable_node_keeps_the_row_and_the_error(db, setup, monkeypatch):
    node, owner, admin, adapter = setup
    config, _, _ = _provision(db, node, owner, admin)

    def _unreachable(_client_name: str) -> str:
        raise HTTPException(status_code=502, detail={"code": "node_unreachable", "message": "нет связи"})

    monkeypatch.setattr(adapter, "delete_wireguard_client", _unreachable)

    with pytest.raises(HTTPException) as exc_info:
        config_provisioning.deprovision_config(db, config=config, actor_username=admin.username, notify=False)

    assert exc_info.value.status_code == 502
    assert db.query(VpnConfig).count() == 1
