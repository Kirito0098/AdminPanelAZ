"""A profile file on a node belongs to exactly one client — never by substring match."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

from app.models import Node, VpnConfig, VpnType
from app.services import client_portal as portal
from app.services.antizapret import AntiZapretService
from app.services.profile_files import (
    extract_client_from_profile_filename,
    profile_files_batch_key,
)

OPENVPN_VARIANTS = {
    "antizapret": ".ovpn",
    "antizapret-udp": "-udp.ovpn",
    "antizapret-tcp": "-tcp.ovpn",
    "vpn": ".ovpn",
    "vpn-udp": "-udp.ovpn",
    "vpn-tcp": "-tcp.ovpn",
}


@pytest.fixture()
def az_root(tmp_path: Path) -> Path:
    root = tmp_path / "antizapret"
    for variant in OPENVPN_VARIANTS:
        (root / "client" / "openvpn" / variant).mkdir(parents=True)
    for proto in ("wireguard", "amneziawg"):
        for variant in ("antizapret", "vpn"):
            (root / "client" / proto / variant).mkdir(parents=True)
    return root


def _touch(az_root: Path, rel: str) -> Path:
    path = az_root / "client" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("profile", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "filename, suffix",
    [
        ("antizapret-petr-(1.2.3.4).ovpn", ".ovpn"),
        ("antizapret-petr-(vpn.example.com)-udp.ovpn", "-udp.ovpn"),
        ("vpn-petr-(1.2.3.4)-tcp.ovpn", "-tcp.ovpn"),
        ("antizapret-petr-(1.2.3.4)-wg.conf", "-wg.conf"),
        ("vpn-petr-(vpn.example.com)-am.conf", "-am.conf"),
        ("antizapret-petr-138.124.37.133.ovpn", ".ovpn"),
        ("vpn-petr-138.124.37.133-wg.conf", "-wg.conf"),
        ("antizapret-petr-138.124.37.133-am.conf", "-am.conf"),
        ("antizapret-petr-138.124-wg.conf", "-wg.conf"),
        ("antizapret-petr.ovpn", ".ovpn"),
        ("vpn-petr-udp.ovpn", "-udp.ovpn"),
        ("vpn-petr-wg.conf", "-wg.conf"),
        ("vpn-petr-am.conf", "-am.conf"),
        ("vpn-petr-2-(1.2.3.4)-wg.conf", "-wg.conf"),
        ("vpn-petr-2-138.124-wg.conf", "-wg.conf"),
        ("vpn-petr-2.ovpn", ".ovpn"),
    ],
)
def test_profile_of_client_matches_exact_client_name(filename: str, suffix: str) -> None:
    client = "petr-2" if "petr-2" in filename else "petr"
    assert extract_client_from_profile_filename(filename, suffix=suffix) == client


@pytest.mark.parametrize(
    "filename, suffix, client",
    [
        ("vpn-petrov-wg.conf", "-wg.conf", "petr"),
        ("antizapret-petrov-(1.2.3.4).ovpn", ".ovpn", "petr"),
        ("vpn-petrov-(1.2.3.4)-udp.ovpn", "-udp.ovpn", "petr"),
        ("antizapret-petrov-138.124.37.133.ovpn", ".ovpn", "petr"),
        ("vpn-petrov-138.124-wg.conf", "-wg.conf", "petr"),
        ("vpn-petr2-(1.2.3.4)-wg.conf", "-wg.conf", "petr"),
        ("vpn-petr-2-(1.2.3.4)-wg.conf", "-wg.conf", "petr"),
        ("vpn-petr-2-138.124-wg.conf", "-wg.conf", "petr"),
        ("petr-(1.2.3.4).ovpn", ".ovpn", "petr"),
        ("vpn-petr-(1.2.3.4)-wg.conf", ".ovpn", "petr"),
        ("vpn-petr-(1.2.3.4).ovpn", "-wg.conf", "petr"),
    ],
)
def test_profile_of_similar_client_is_rejected(filename: str, suffix: str, client: str) -> None:
    assert extract_client_from_profile_filename(filename, suffix=suffix) != client


def test_generic_lookup_without_directory_suffix_rejects_prefix_client() -> None:
    assert extract_client_from_profile_filename("vpn-petrov-wg.conf") == "petrov"
    assert extract_client_from_profile_filename("vpn-petrov-wg.conf") != "petr"
    assert extract_client_from_profile_filename("antizapret-petr-(1.2.3.4).ovpn") == "petr"


def test_service_lists_only_own_profiles_for_every_protocol(az_root: Path) -> None:
    _touch(az_root, "openvpn/antizapret/antizapret-petr-(1.2.3.4).ovpn")
    _touch(az_root, "openvpn/antizapret/antizapret-petrov-(1.2.3.4).ovpn")
    _touch(az_root, "openvpn/antizapret-udp/antizapret-petr-(1.2.3.4)-udp.ovpn")
    _touch(az_root, "openvpn/antizapret-udp/antizapret-petrov-(1.2.3.4)-udp.ovpn")
    _touch(az_root, "openvpn/antizapret-tcp/antizapret-petr-138.124.37.133-tcp.ovpn")
    _touch(az_root, "openvpn/antizapret-tcp/antizapret-petrov-138.124.37.133-tcp.ovpn")
    _touch(az_root, "openvpn/vpn/vpn-petr-(1.2.3.4).ovpn")
    _touch(az_root, "openvpn/vpn/vpn-petrov-(1.2.3.4).ovpn")
    _touch(az_root, "openvpn/vpn-udp/vpn-petr-udp.ovpn")
    _touch(az_root, "openvpn/vpn-udp/vpn-petrov-udp.ovpn")
    _touch(az_root, "openvpn/vpn-tcp/vpn-petr-(1.2.3.4)-tcp.ovpn")
    _touch(az_root, "openvpn/vpn-tcp/vpn-petrov-(1.2.3.4)-tcp.ovpn")
    _touch(az_root, "wireguard/antizapret/antizapret-petr-(1.2.3.4)-wg.conf")
    _touch(az_root, "wireguard/antizapret/antizapret-petrov-(1.2.3.4)-wg.conf")
    _touch(az_root, "wireguard/vpn/vpn-petr-138.124-wg.conf")
    _touch(az_root, "wireguard/vpn/vpn-petrov-138.124-wg.conf")
    _touch(az_root, "amneziawg/antizapret/antizapret-petr-(1.2.3.4)-am.conf")
    _touch(az_root, "amneziawg/antizapret/antizapret-petrov-(1.2.3.4)-am.conf")
    _touch(az_root, "amneziawg/vpn/vpn-petr-am.conf")
    _touch(az_root, "amneziawg/vpn/vpn-petrov-am.conf")

    service = AntiZapretService(base_path=az_root)

    openvpn = service.get_profile_files("petr", VpnType.openvpn)
    assert len(openvpn) == len(OPENVPN_VARIANTS)
    assert all("petrov" not in item["filename"] for item in openvpn)
    assert {item["variant"] for item in openvpn} == set(OPENVPN_VARIANTS)

    wireguard = service.get_profile_files("petr", VpnType.wireguard)
    assert len(wireguard) == 4
    assert all("petrov" not in item["filename"] for item in wireguard)
    assert {(item["protocol"], item["variant"]) for item in wireguard} == {
        ("wireguard", "antizapret"),
        ("wireguard", "vpn"),
        ("amneziawg", "antizapret"),
        ("amneziawg", "vpn"),
    }

    assert service.get_profile_files("nobody", VpnType.openvpn) == []
    assert service.get_profile_files("nobody", VpnType.wireguard) == []


def _portal_db(*, configs: list[MagicMock], node: MagicMock) -> MagicMock:
    db = MagicMock()

    def query(model):
        q = MagicMock()
        if model is VpnConfig:
            q.filter.return_value.all.return_value = configs
        elif model is Node:
            q.filter.return_value.first.return_value = node
        else:
            q.filter.return_value.first.return_value = None
            q.filter.return_value.all.return_value = []
        return q

    db.query.side_effect = query
    db.get.return_value = None
    return db


def test_node_agent_profile_files_route_keeps_foreign_files_out(az_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.delenv("NODE_AGENT_ALLOWED_IPS", raising=False)

    from fastapi.testclient import TestClient

    import node_agent.main as agent_main

    _touch(az_root, "wireguard/antizapret/antizapret-petr-(1.2.3.4)-wg.conf")
    _touch(az_root, "wireguard/antizapret/antizapret-petrov-(1.2.3.4)-wg.conf")
    headers = {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}
    with patch.object(agent_main, "service", AntiZapretService(base_path=az_root)):
        response = TestClient(agent_main.app).get(
            "/profiles/files",
            params={"client_name": "petr", "vpn_type": "wireguard"},
            headers=headers,
        )

    assert response.status_code == 200
    assert [item["filename"] for item in response.json()["files"]] == [
        "antizapret-petr-(1.2.3.4)-wg.conf"
    ]


def test_client_portal_refuses_foreign_profile_path(az_root: Path) -> None:
    own = _touch(az_root, "openvpn/antizapret/antizapret-petr-(1.2.3.4).ovpn")
    foreign = _touch(az_root, "openvpn/antizapret/antizapret-petrov-(1.2.3.4).ovpn")
    service = AntiZapretService(base_path=az_root)
    adapter = MagicMock()
    adapter.get_profile_files.side_effect = service.get_profile_files
    cfg = MagicMock()
    cfg.id = 7
    cfg.node_id = 3
    cfg.client_name = "petr"
    cfg.vpn_type = VpnType.openvpn
    cfg.owner_id = None
    cfg.ha_primary_config_id = None
    db = _portal_db(configs=[cfg], node=MagicMock(id=3))

    with (
        patch("app.services.client_portal.get_adapter_for_node", return_value=adapter),
        patch("app.services.feature_guards.get_feature_service") as feats,
        patch(
            "app.services.client_portal.get_default_visible_vpn_profiles",
            return_value={
                "routes": ["az", "vpn"],
                "protocols": ["openvpn", "wireguard", "amneziawg", "amneziawg2"],
                "openvpn_groups": ["udp_tcp", "udp", "tcp"],
            },
        ),
        patch(
            "app.services.client_portal.feature_flags_from_service",
            return_value={"openvpn": True, "wireguard": True, "amneziawg": True, "awg2": True},
        ),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]) as load_hosts,
        patch("app.services.client_portal.read_profile_files_for_delivery", return_value=["content"]) as read_file,
    ):
        feats.return_value.is_enabled.return_value = True
        with pytest.raises(HTTPException) as rejected:
            portal._read_client_portal_profile(db, node_id=3, client_name="petr", path=str(foreign))
        assert rejected.value.status_code == 404
        read_file.assert_not_called()
        load_hosts.assert_not_called()

        filename, content = portal._read_client_portal_profile(
            db, node_id=3, client_name="petr", path=str(own)
        )

    assert content == "content"
    assert filename.endswith(".ovpn")
    read_file.assert_called_once()


def _ovpn_with_cert(common_name: str) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return f"client\n<cert>\n{cert.public_bytes(serialization.Encoding.PEM).decode()}</cert>\n"


def test_default_antizapret_client_gets_only_its_own_shortened_profiles(az_root: Path, tmp_path, monkeypatch) -> None:
    """client.sh drops ``antizapret-`` from file names, so the file may also belong to a client ``client`` (#38)."""
    wg_dir = tmp_path / "wireguard"
    wg_dir.mkdir()
    monkeypatch.setattr("app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR", wg_dir)
    (wg_dir / "antizapret.conf").write_text(
        "# Client = antizapret-client\n[Peer]\nAllowedIPs = 10.29.8.2/32\n\n"
        "# Client = client\n[Peer]\nAllowedIPs = 10.29.8.3/32\n",
        encoding="utf-8",
    )
    ovpn = _touch(az_root, "openvpn/antizapret/antizapret-client-(1.2.3.4).ovpn")
    conf = _touch(az_root, "wireguard/antizapret/antizapret-client-(1.2.3.4)-wg.conf")
    service = AntiZapretService(az_root)

    def paths(vpn_type: VpnType) -> list[str]:
        # The whole-node listing must judge ownership exactly like a single lookup.
        names = ["client", "antizapret-client", "nobody"]
        batch = service.get_profile_files_batch([(name, vpn_type) for name in names])
        assert batch == {
            profile_files_batch_key(name, vpn_type): service.get_profile_files(name, vpn_type) for name in names
        }
        return [item["path"] for item in batch[profile_files_batch_key("antizapret-client", vpn_type)]]

    ovpn.write_text(_ovpn_with_cert("antizapret-client"), encoding="utf-8")
    conf.write_text("[Interface]\nAddress = 10.29.8.2/32\n", encoding="utf-8")
    assert paths(VpnType.openvpn) == [str(ovpn)]
    assert paths(VpnType.wireguard) == [str(conf)]

    ovpn.write_text(_ovpn_with_cert("client"), encoding="utf-8")
    conf.write_text("[Interface]\nAddress = 10.29.8.3/32\n", encoding="utf-8")
    assert paths(VpnType.openvpn) == []
    assert paths(VpnType.wireguard) == []


def test_batch_reads_each_directory_once(az_root: Path, monkeypatch) -> None:
    names = [f"user{number}" for number in range(20)]
    for name in names:
        _touch(az_root, f"openvpn/antizapret/antizapret-{name}-(1.2.3.4).ovpn")
        _touch(az_root, f"openvpn/vpn/vpn-{name}-(1.2.3.4).ovpn")
    listed: list[str] = []
    real_iterdir = Path.iterdir
    monkeypatch.setattr(Path, "iterdir", lambda self: listed.append(str(self)) or real_iterdir(self))

    files = AntiZapretService(az_root).get_profile_files_batch([(name, VpnType.openvpn) for name in names])

    assert [len(files[profile_files_batch_key(name, VpnType.openvpn)]) for name in names] == [2] * len(names)
    assert len(listed) == len(set(listed))
