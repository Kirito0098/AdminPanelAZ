from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, OpenVpnAccessPolicy, WgAccessPolicy
from app.services.policy_import import copy_access_policies_from_node


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session, engine
    session.close()
    engine.dispose()


def _selects(engine):
    calls: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            calls.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    return calls


def _seed(session, count: int):
    source = Node(id=1, name="source", host="s", is_local=True)
    target = Node(id=2, name="target", host="t", is_local=False)
    session.add_all([source, target])
    session.add_all(
        [OpenVpnAccessPolicy(node_id=1, client_name=f"ovpn{index}") for index in range(count)]
    )
    session.add_all([WgAccessPolicy(node_id=1, client_name=f"wg{index}") for index in range(count)])
    session.commit()
    return source, target


def _replace_source_clients(session, count: int) -> None:
    session.query(OpenVpnAccessPolicy).filter(OpenVpnAccessPolicy.node_id == 1).delete()
    session.query(WgAccessPolicy).filter(WgAccessPolicy.node_id == 1).delete()
    session.query(OpenVpnAccessPolicy).filter(OpenVpnAccessPolicy.node_id == 2).delete()
    session.query(WgAccessPolicy).filter(WgAccessPolicy.node_id == 2).delete()
    session.add_all(
        [OpenVpnAccessPolicy(node_id=1, client_name=f"o{index}") for index in range(count)]
    )
    session.add_all([WgAccessPolicy(node_id=1, client_name=f"w{index}") for index in range(count)])
    session.commit()


def test_copy_uses_constant_number_of_queries(db):
    session, engine = db
    source, target = _seed(session, 10)

    selects = _selects(engine)
    copy_access_policies_from_node(session, source, target)
    assert len(selects) == 3
    assert session.query(OpenVpnAccessPolicy).filter(OpenVpnAccessPolicy.node_id == 2).count() == 10
    assert session.query(WgAccessPolicy).filter(WgAccessPolicy.node_id == 2).count() == 10

    _replace_source_clients(session, 40)
    selects = _selects(engine)
    copy_access_policies_from_node(session, source, target)
    assert len(selects) == 3
    assert session.query(OpenVpnAccessPolicy).filter(OpenVpnAccessPolicy.node_id == 2).count() == 40
    assert session.query(WgAccessPolicy).filter(WgAccessPolicy.node_id == 2).count() == 40
