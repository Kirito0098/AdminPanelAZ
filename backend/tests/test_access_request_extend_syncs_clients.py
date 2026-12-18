"""Одобрение заявки «продление доступа» продлевает и клиентов абонента.

Регрессия (Fider #54): одобрение обновляло только ``User.access_until``, а конфиги
оставались с ``access_expired`` и в ``banned_clients`` до ручной «Синхронизировать с юзером».
Прямое продление из карточки абонента каскадирует на клиентов — заявка должна так же.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    User,
    UserAccessRequest,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services import access_until as access_until_module
from app.services import user_access_requests as uar
from app.services import user_subscription as us
from app.services.node_sync import policy_sync

DAYS = 30


class _FakePolicyService:
    """Записывает reconcile вместо похода на узел."""

    def __init__(self, calls: list[tuple[str, str]], *, fail: bool = False) -> None:
        self.calls = calls
        self.fail = fail

    def _reconcile(self, protocol: str, client_name: str) -> None:
        if self.fail:
            raise ConnectionError("node offline")
        self.calls.append((protocol, client_name))

    def reconcile_openvpn(self, client_name):
        self._reconcile("openvpn", client_name)

    def reconcile_wg(self, client_name, **_kwargs):
        self._reconcile("wireguard", client_name)

    def reconcile_awg2(self, client_name, **_kwargs):
        self._reconcile("amneziawg2", client_name)

    def get_openvpn_policy(self, client_name):
        return {}

    get_wg_policy = get_awg2_policy = get_openvpn_policy


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def reconciled(monkeypatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    service = _FakePolicyService(calls)
    for module in (access_until_module, us):
        monkeypatch.setattr(module, "_policy_service_for_node", lambda db, node: service)
    monkeypatch.setattr(policy_sync, "maybe_replicate_policy_op", lambda *a, **k: None)
    monkeypatch.setattr("app.services.user_access_extend.on_user_access_extended", lambda *a, **k: None)
    return calls


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _seed(db) -> tuple[User, User, UserAccessRequest, datetime]:
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    expired = _now() - timedelta(days=2)
    owner = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        telegram_id="111",
        access_until=expired,
    )
    node = Node(name="n1", host="10.0.0.1")
    db.add_all([admin, owner, node])
    db.commit()

    for vpn_type, model in (
        (VpnType.openvpn, OpenVpnAccessPolicy),
        (VpnType.wireguard, WgAccessPolicy),
        (VpnType.amneziawg2, AmneziaWg2AccessPolicy),
    ):
        db.add(VpnConfig(node_id=node.id, client_name="Alice", vpn_type=vpn_type, owner_id=owner.id))
        row = model(
            node_id=node.id,
            client_name="Alice" if vpn_type == VpnType.openvpn else "alice",
            block_reason="access_expired",
            is_temp_blocked=True,
        )
        access_until_module._set_row_access_until(
            "openvpn" if vpn_type == VpnType.openvpn else vpn_type.value, row, expired
        )
        db.add(row)
    request = UserAccessRequest(
        request_type=uar.REQUEST_TYPE_EXTEND,
        user_id=owner.id,
        telegram_id="111",
        status="pending",
    )
    db.add(request)
    db.commit()
    return admin, owner, request, expired


def _policy_deadlines(db) -> dict[str, datetime | None]:
    return {
        "openvpn": access_until_module._row_access_until("openvpn", db.query(OpenVpnAccessPolicy).one()),
        "wireguard": access_until_module._row_access_until("wireguard", db.query(WgAccessPolicy).one()),
        "amneziawg2": access_until_module._row_access_until("amneziawg2", db.query(AmneziaWg2AccessPolicy).one()),
    }


def test_approve_extend_moves_owned_clients_to_the_new_deadline(db, reconciled):
    admin, owner, request, _expired = _seed(db)

    uar.approve_request(db, request_id=request.id, admin=admin, ad_hoc={"days": DAYS})

    db.refresh(owner)
    assert owner.access_until > _now() + timedelta(days=DAYS - 1)
    new_until = us.get_user_access_until(owner)
    assert _policy_deadlines(db) == {"openvpn": new_until, "wireguard": new_until, "amneziawg2": new_until}
    assert sorted(reconciled) == [
        ("amneziawg2", "alice"),
        ("openvpn", "Alice"),
        ("wireguard", "alice"),
    ]


def test_approve_extend_survives_offline_node(db, monkeypatch, reconciled):
    admin, owner, request, expired = _seed(db)
    broken = _FakePolicyService([], fail=True)
    for module in (access_until_module, us):
        monkeypatch.setattr(module, "_policy_service_for_node", lambda db, node: broken)

    approved = uar.approve_request(db, request_id=request.id, admin=admin, ad_hoc={"days": DAYS})

    assert approved.status == "approved"
    db.refresh(owner)
    assert owner.access_until > expired + timedelta(days=DAYS - 1)
    # Срок клиентов уже записан в БД: когда узел вернётся, reconcile снимет бан.
    assert set(_policy_deadlines(db).values()) == {us.get_user_access_until(owner)}
