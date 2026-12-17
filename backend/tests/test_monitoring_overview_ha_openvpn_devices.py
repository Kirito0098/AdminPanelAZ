from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole, VpnConfig, VpnType
from app.schemas import OpenVpnClient
from app.services import monitoring_overview


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    try:
        yield make
    finally:
        engine.dispose()


def _client(
    *,
    node_id: int,
    node_name: str,
    client_id: str,
    address: str,
    virtual: str,
    received: int = 100,
) -> OpenVpnClient:
    return OpenVpnClient(
        common_name="bob",
        real_address=address,
        virtual_address=virtual,
        bytes_received=received,
        bytes_sent=received,
        connected_since="2026-12-17 10:00:00",
        connected_since_ts=1765965600,
        profile="antizapret-udp",
        client_id=client_id,
        node_id=node_id,
        node_name=node_name,
        data_source="management_socket",
    )


def _payload(node: Node, clients: list[OpenVpnClient]) -> dict:
    return {
        "node": node,
        "ovpn_clients": clients,
        "wireguard_peers": [],
        "amneziawg2_peers": [],
        "services": [],
        "server_ip": "203.0.113.10",
        "error": None,
        "cpu_percent": None,
        "memory_percent": None,
        "total_traffic_bytes": None,
        "cidr_routes_count": None,
    }


def _prepare_overview_seams(monkeypatch):
    monkeypatch.setattr(monitoring_overview, "_load_proxy_noc_context", lambda _db: (set(), {}))
    monkeypatch.setattr(monitoring_overview, "lookup_ips_geo", lambda _ips: {})
    monkeypatch.setattr(monitoring_overview, "load_client_owners", lambda _db, _node_ids=None: {})
    monkeypatch.setattr(monitoring_overview, "resolve_geoip_mode", lambda: "none")


def test_ha_dedupe_keeps_multiple_openvpn_devices_of_one_client(factory, monkeypatch):
    with factory() as db:
        node_a = Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online)
        node_b = Node(id=2, name="node-b", host="h2", is_local=False, status=NodeStatus.online)
        owner = User(id=1, username="owner", password_hash="x", role=UserRole.admin, is_active=True)
        db.add_all([node_a, node_b, owner])
        db.commit()
        group = NodeSyncGroup(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=node_a.id,
            replica_node_ids="[2]",
            sync_mode="auto",
        )
        db.add(group)
        db.commit()
        db.refresh(group)
        primary_config = VpnConfig(
            node_id=node_a.id,
            client_name="bob",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
            sync_group_id=group.id,
        )
        db.add(primary_config)
        db.commit()
        db.refresh(primary_config)
        db.add(
            VpnConfig(
                node_id=node_b.id,
                client_name="bob",
                vpn_type=VpnType.openvpn,
                owner_id=owner.id,
                sync_group_id=group.id,
                ha_primary_config_id=primary_config.id,
            )
        )
        db.commit()

        payloads = [
            _payload(
                node_a,
                [
                    _client(
                        node_id=node_a.id,
                        node_name=node_a.name,
                        client_id="101",
                        address="198.51.100.10:1111",
                        virtual="10.8.0.2",
                    ),
                    _client(
                        node_id=node_a.id,
                        node_name=node_a.name,
                        client_id="102",
                        address="198.51.100.11:2222",
                        virtual="10.8.0.3",
                    ),
                ],
            ),
            _payload(
                node_b,
                [
                    _client(
                        node_id=node_b.id,
                        node_name=node_b.name,
                        client_id="103",
                        address="198.51.100.12:3333",
                        virtual="10.8.0.4",
                    )
                ],
            ),
        ]
        _prepare_overview_seams(monkeypatch)
        monkeypatch.setattr(
            monitoring_overview, "_collect_nodes_monitoring_data", lambda _db: payloads
        )

        overview = monitoring_overview.build_federated_monitoring_overview(db, ha_mode="dedupe")

    assert len(overview.openvpn_clients) == 3
    assert overview.total_connected_openvpn == 3
    assert {
        (client.node_id, client.client_id) for client in overview.openvpn_clients
    } == {(1, "101"), (1, "102"), (2, "103")}


def test_solo_dedupe_keeps_two_devices_of_one_client_on_the_same_node():
    clients = [
        _client(
            node_id=1,
            node_name="node-a",
            client_id="201",
            address="198.51.100.20:1111",
            virtual="10.8.0.10",
        ),
        _client(
            node_id=1,
            node_name="node-a",
            client_id="202",
            address="198.51.100.21:2222",
            virtual="10.8.0.11",
        ),
    ]

    aggregated = monitoring_overview._aggregate_ha_openvpn_clients(clients, {})

    assert [client.client_id for client in aggregated] == ["201", "202"]
