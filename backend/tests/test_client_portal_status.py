"""Client portal status and traffic counters are reported per VPN protocol."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    OpenVpnAccessPolicy,
    User,
    UserRole,
    UserTrafficStatProtocol,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services import client_portal as portal


def test_client_portal_status_and_traffic_are_per_protocol(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        node = Node(name="node-1", host="10.0.0.1", node_kind="vpn", node_metadata="{}")
        user = User(username="alice", password_hash="x", role=UserRole.user, is_active=True)
        db.add_all([node, user])
        db.commit()
        db.refresh(node)
        db.refresh(user)
        future = datetime.utcnow() + timedelta(days=30)
        ovpn_cfg = VpnConfig(node_id=node.id, client_name="alice", vpn_type=VpnType.openvpn, owner_id=user.id)
        wg_cfg = VpnConfig(node_id=node.id, client_name="alice", vpn_type=VpnType.wireguard, owner_id=user.id)
        db.add_all([ovpn_cfg, wg_cfg])
        db.commit()
        db.refresh(ovpn_cfg)
        db.refresh(wg_cfg)
        limit = 5 * 1024**3
        db.add_all(
            [
                OpenVpnAccessPolicy(
                    node_id=node.id,
                    client_name="alice",
                    is_permanent_blocked=True,
                    access_until=future,
                ),
                WgAccessPolicy(node_id=node.id, client_name="alice", expires_at=future, traffic_limit_bytes=limit),
                UserTrafficStatProtocol(
                    node_id=node.id, common_name="alice", protocol_type="openvpn", total_received=1024, total_sent=1024
                ),
                UserTrafficStatProtocol(
                    node_id=node.id, common_name="alice", protocol_type="wireguard", total_received=2048, total_sent=2048
                ),
            ]
        )
        db.commit()

        files_meta = [
            {
                "path": "/tmp/alice.ovpn",
                "label": "alice",
                "filename": "alice.ovpn",
                "vpn_type": "openvpn",
                "config_id": ovpn_cfg.id,
                "client_name": "alice",
            },
            {
                "path": "/tmp/alice.conf",
                "label": "alice",
                "filename": "alice.conf",
                "vpn_type": "wireguard",
                "config_id": wg_cfg.id,
                "client_name": "alice",
            },
        ]
        monkeypatch.setattr(portal, "_list_files_for_configs", lambda _db, _configs: files_meta)

        entry = portal._build_node_portal_entries(
            db,
            token="tok",
            node_id=node.id,
            client_names=["alice"],
            base="https://portal.example",
            owner_id=user.id,
        )[0]

        assert entry["status_by_protocol"]["openvpn"]["status"] == "blocked"
        assert entry["status_by_protocol"]["openvpn"]["traffic_used_bytes"] == 2048
        assert entry["status_by_protocol"]["openvpn"]["traffic_limit_bytes"] is None
        assert entry["status_by_protocol"]["wireguard"]["status"] == "active"
        assert entry["status_by_protocol"]["wireguard"]["traffic_used_bytes"] == 4096
        assert entry["status_by_protocol"]["wireguard"]["traffic_limit_bytes"] == limit
        assert entry["status"]["status"] == "blocked"
    finally:
        db.close()
        engine.dispose()
