"""Tests for client portal domain, tokens, and public download."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.models import ClientPortalToken, UserPortalToken, VpnConfig, VpnType
from app.routers import client_portal as client_portal_router
from app.routers import public_portal as public_portal_router
from app.services import client_portal as portal
from app.services import node_adapter
from app.services import unlock_codes
from app.services.profile_files import profile_files_batch_key


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def test_normalize_portal_domain_strips_scheme_and_path():
    assert portal.normalize_portal_domain("https://Sub.Example.com/foo") == "sub.example.com"
    assert portal.normalize_portal_domain("sub.example.com:8443") == "sub.example.com"
    assert portal.normalize_portal_domain("") == ""
    with pytest.raises(ValueError):
        portal.normalize_portal_domain("not a host")


def test_resolve_portal_base_url_none_without_domain():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    assert portal.resolve_portal_base_url(db) is None


def test_resolve_portal_base_url_none_when_not_ready():
    db = MagicMock()
    row = MagicMock()
    row.value = "sub.example.com"
    db.query.return_value.filter.return_value.first.return_value = row
    with (
        patch("app.services.client_portal.get_settings") as gs,
        patch("app.services.env_file.EnvFileService") as env_cls,
        patch("app.services.panel_publish_info.resolve_panel_publish_mode", return_value="behind_nginx"),
        patch("app.services.panel_publish_info.resolve_active_publish_mode_key", return_value="nginx_le"),
        patch("app.services.panel_publish_info.build_portal_publish_status") as bps,
    ):
        gs.return_value.domain = "panel.example.com"
        gs.return_value.https_public_port = 443
        env = env_cls.return_value
        env.get_env_value.side_effect = lambda key, default="": {
            "DOMAIN": "panel.example.com",
            "SSL_CERT": "",
            "BEHIND_NGINX": "1",
            "USE_HTTPS": "1",
            "BACKEND_HOST": "127.0.0.1",
            "BACKEND_PORT": "8000",
            "HTTPS_PUBLIC_PORT": "443",
            "PUBLISH_MODE": "nginx_le",
        }.get(key, default)
        bps.return_value = {"portal_ready": False, "portal_access_url": ""}
        assert portal.resolve_portal_base_url(db) is None


def test_resolve_portal_base_url_ignores_panel_access_path():
    """Portal host is always at /; panel ACCESS_PATH must not appear in portal links."""
    db = MagicMock()
    row = MagicMock()
    row.value = "portal.example.com"
    db.query.return_value.filter.return_value.first.return_value = row
    with (
        patch("app.services.client_portal.get_settings") as gs,
        patch("app.services.env_file.EnvFileService") as env_cls,
        patch("app.services.panel_publish_info.resolve_panel_publish_mode", return_value="behind_nginx"),
        patch("app.services.panel_publish_info.resolve_active_publish_mode_key", return_value="nginx_le"),
        patch("app.services.panel_publish_info.build_portal_publish_status") as bps,
    ):
        gs.return_value.https_public_port = 443
        gs.return_value.access_path = "/panel"
        gs.return_value.domain = "panel.example.com"
        env = env_cls.return_value
        env.get_env_value.side_effect = lambda key, default="": {
            "DOMAIN": "panel.example.com",
            "SSL_CERT": "/c.pem",
            "BEHIND_NGINX": "1",
            "USE_HTTPS": "1",
            "BACKEND_HOST": "127.0.0.1",
            "BACKEND_PORT": "8000",
            "HTTPS_PUBLIC_PORT": "443",
            "PUBLISH_MODE": "nginx_le",
        }.get(key, default)
        bps.return_value = {"portal_ready": True, "portal_access_url": "https://portal.example.com/"}
        assert portal.resolve_portal_base_url(db) == "https://portal.example.com"
        assert "/panel" not in (portal.resolve_portal_base_url(db) or "")


def test_assert_portal_host_mismatch():
    db = MagicMock()
    row = MagicMock()
    row.value = "sub.example.com"
    db.query.return_value.filter.return_value.first.return_value = row
    with pytest.raises(HTTPException) as ei:
        portal.assert_portal_host(db, "panel.example.com")
    assert ei.value.status_code == 404


def test_get_valid_portal_token_revoked():
    db = MagicMock()
    row = ClientPortalToken(
        id=1,
        token="abc",
        node_id=1,
        client_name="alice",
        revoked_at=_utc_now_naive(),
    )
    empty = MagicMock()
    empty.filter.return_value.first.return_value = None
    revoked = MagicMock()
    revoked.filter.return_value.first.return_value = row
    db.query.side_effect = [revoked, empty]
    with pytest.raises(HTTPException) as ei:
        portal.get_valid_portal_token(db, "abc")
    assert ei.value.status_code == 404
    assert ei.value.detail == portal.PORTAL_LINK_INVALID_DETAIL


def test_get_valid_portal_token_resolves_user_token():
    db = MagicMock()
    row = UserPortalToken(id=2, token="usr", user_id=7, revoked_at=None)
    empty = MagicMock()
    empty.filter.return_value.first.return_value = None
    active = MagicMock()
    active.filter.return_value.first.return_value = row
    db.query.side_effect = [empty, active]
    resolved = portal.get_valid_portal_token(db, "usr")
    assert resolved.kind == "user"
    assert resolved.user_row is row


def test_new_token_value_retries_when_value_exists_in_other_portal_table():
    with (
        patch("app.services.client_portal.secrets.token_urlsafe", side_effect=["dup", "fresh"]),
        patch("app.services.client_portal._token_exists", side_effect=[True, False]),
    ):
        assert portal._new_token_value(MagicMock(), prefix="c_") == "c_fresh"


def test_create_paths_namespace_tokens_across_tables():
    client_db = MagicMock()
    user_db = MagicMock()
    configs = [VpnConfig(node_id=1, client_name="alice")]
    with (
        patch("app.services.client_portal.ensure_client_configs", return_value=configs),
        patch("app.services.client_portal.ensure_portal_user"),
        patch("app.services.client_portal._active_token", return_value=None),
        patch("app.services.client_portal._active_user_token", return_value=None),
        patch("app.services.client_portal.secrets.token_urlsafe", side_effect=["shared", "shared"]),
        patch("app.services.client_portal._token_exists", return_value=False),
    ):
        client_row = portal.get_or_create_portal_token(client_db, client_name="alice")
        user_row = portal.get_or_create_user_portal_token(user_db, user_id=7)

    assert client_row.token == "c_shared"
    assert user_row.token == "u_shared"
    assert client_row.token != user_row.token


@pytest.fixture
def public_client():
    app = FastAPI()
    app.include_router(public_portal_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    with TestClient(app) as c:
        yield c


def test_public_meta_requires_matching_host(public_client):
    db = MagicMock()
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host", side_effect=HTTPException(status_code=404, detail="Not found")),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service"),
    ):
        feats.return_value.is_enabled.return_value = True
        ip_svc.get_client_ip.return_value = "203.0.113.1"
        public_client.app.dependency_overrides[get_db] = lambda: db
        resp = public_client.get("/api/public/portal/tok", headers={"Host": "wrong.example.com"})
    assert resp.status_code == 404


def test_public_download_returns_attachment(public_client):
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch("app.routers.public_portal.read_portal_profile", return_value=("alice.ovpn", b"client\n")),
    ):
        feats.return_value.is_enabled.return_value = True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.get(
            "/api/public/portal/tok/download",
            params={"path": "/tmp/alice.ovpn"},
            headers={"Host": "sub.example.com"},
        )
    assert resp.status_code == 200
    assert resp.content == b"client\n"
    assert "alice.ovpn" in resp.headers.get("content-disposition", "")
    rl.consume.assert_called_once_with("198.51.100.1")


def test_public_download_passes_file_id_query_param(public_client):
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service"),
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch("app.routers.public_portal.read_portal_profile", return_value=("alice.ovpn", b"client\n")) as read_profile,
    ):
        feats.return_value.is_enabled.return_value = True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.get(
            "/api/public/portal/tok/download",
            params={"file_id": "f_abc123", "node_id": 2, "client_name": "bob"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 200
    read_profile.assert_called_once_with(
        ANY,
        token_row,
        None,
        file_id="f_abc123",
        node_id=2,
        client_name="bob",
    )


def test_link_response_builds_page_url():
    db = MagicMock()
    row = MagicMock()
    row.value = "sub.example.com"
    db.query.return_value.filter.return_value.first.return_value = row
    token = ClientPortalToken(token="XxYy", node_id=1, client_name="bob", revoked_at=None)
    with (
        patch("app.services.client_portal.get_settings") as gs,
        patch("app.services.env_file.EnvFileService") as env_cls,
        patch("app.services.panel_publish_info.resolve_panel_publish_mode", return_value="behind_nginx"),
        patch("app.services.panel_publish_info.resolve_active_publish_mode_key", return_value="nginx_le"),
        patch("app.services.panel_publish_info.build_portal_publish_status") as bps,
    ):
        gs.return_value.https_public_port = 443
        gs.return_value.access_path = ""
        gs.return_value.domain = "panel.example.com"
        env = env_cls.return_value
        env.get_env_value.side_effect = lambda key, default="": {
            "DOMAIN": "panel.example.com",
            "SSL_CERT": "/c.pem",
            "BEHIND_NGINX": "1",
            "USE_HTTPS": "1",
            "BACKEND_HOST": "127.0.0.1",
            "BACKEND_PORT": "8000",
            "HTTPS_PUBLIC_PORT": "443",
            "PUBLISH_MODE": "nginx_le",
        }.get(key, default)
        bps.return_value = {"portal_ready": True, "portal_access_url": "https://sub.example.com/"}
        payload = portal.link_response(db, token)
    assert payload["url"] == "https://sub.example.com/p/XxYy"
    assert payload["token"] == "XxYy"


def test_build_portal_status_active_unlimited(status_db):
    from app.models import OpenVpnAccessPolicy, UserTrafficStatProtocol

    status_db.add(OpenVpnAccessPolicy(node_id=1, client_name="alice"))
    status_db.add(
        UserTrafficStatProtocol(
            node_id=1,
            common_name="alice",
            protocol_type="openvpn",
            total_received=1024,
            total_sent=2048,
        )
    )
    status_db.commit()
    cfg = SimpleNamespace(vpn_type=VpnType.openvpn, expires_at=None, cert_expires_at=None)
    status = portal.build_portal_status(status_db, node_id=1, client_name="alice", configs=[cfg])
    assert status["status"] == "active"
    assert status["expires_label"] == "Бессрочно"
    assert status["traffic_used_bytes"] == 3072
    assert status["traffic_limit_bytes"] is None
    assert "/ ∞" in status["traffic_label"]


def test_build_portal_status_marks_access_until_expired_even_if_cert_valid(status_db):
    from app.models import OpenVpnAccessPolicy

    now = _utc_now_naive()
    expired_until = now - timedelta(days=1)
    status_db.add(
        OpenVpnAccessPolicy(node_id=1, client_name="test1", access_until=expired_until)
    )
    status_db.commit()
    cfg = SimpleNamespace(
        vpn_type=VpnType.openvpn,
        expires_at=None,
        cert_expires_at=now + timedelta(days=25),
    )
    status = portal.build_portal_status(status_db, node_id=1, client_name="test1", configs=[cfg])
    assert status["status"] == "expired"
    assert status["expires_label"].startswith("истёк ")
    assert status["expires_at"] == (expired_until.isoformat() + "Z")


def test_public_portal_redeem_returns_access_until(public_client):
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    fixed_until = datetime(2030, 1, 8, 12, 30)
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch(
            "app.routers.public_portal.redeem_public_portal_code",
            return_value={
                "grant_days": 7,
                "protocols_applied": ["openvpn"],
                "access_until_by_protocol": {"openvpn": fixed_until.isoformat()},
                "access_until": fixed_until.isoformat(),
            },
        ),
    ):
        feats.return_value.is_enabled.side_effect = lambda key: True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 200
    assert resp.json() == {
        "ok": True,
        "grant_days": 7,
        "protocols_applied": ["openvpn"],
        "access_until": fixed_until.isoformat(),
        "access_until_by_protocol": {"openvpn": fixed_until.isoformat()},
    }
    rl.consume.assert_called_once_with("198.51.100.1")


def test_public_portal_redeem_returns_bad_request_for_redeem_errors(public_client):
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch(
            "app.routers.public_portal.redeem_public_portal_code",
            side_effect=ValueError("Этот ключ вы уже активировали."),
        ),
    ):
        feats.return_value.is_enabled.side_effect = lambda key: True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "Этот ключ вы уже активировали."
    rl.consume.assert_called_once_with("198.51.100.1")


def test_public_portal_redeem_rejects_wrong_host_before_features(public_client):
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host", side_effect=HTTPException(status_code=404, detail="Not found")),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
    ):
        resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "wrong.example.com"},
        )

    assert resp.status_code == 404
    feats.assert_not_called()
    ip_svc.get_client_ip.assert_not_called()
    rl.consume.assert_not_called()


def test_public_portal_redeem_rate_limit_propagates(public_client):
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
        patch("app.routers.public_portal.get_valid_portal_token") as get_token,
        patch("app.routers.public_portal.redeem_public_portal_code") as redeem,
    ):
        ip_svc.get_client_ip.return_value = "198.51.100.9"
        rl.consume.side_effect = HTTPException(status_code=429, detail="too many")
        resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 429
    assert resp.json()["detail"] == "too many"
    feats.assert_not_called()
    get_token.assert_not_called()
    redeem.assert_not_called()


def test_public_download_passes_user_target_query_params(public_client):
    user_token = UserPortalToken(id=1, token="tok", user_id=10, revoked_at=None)
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service") as rl,
        patch("app.routers.public_portal.get_valid_portal_token", return_value=user_token),
        patch("app.routers.public_portal.read_portal_profile", return_value=("bob.ovpn", b"client\n")) as read_profile,
    ):
        feats.return_value.is_enabled.return_value = True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.get(
            "/api/public/portal/tok/download",
            params={"path": "/tmp/bob.ovpn", "node_id": 2, "client_name": "bob"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 200
    read_profile.assert_called_once_with(
        ANY,
        user_token,
        "/tmp/bob.ovpn",
        file_id=None,
        node_id=2,
        client_name="bob",
    )
    rl.consume.assert_called_once_with("198.51.100.1")


def test_build_user_portal_payload_lists_clients_and_marks_expired_subscription():
    db = MagicMock()
    expired_user = MagicMock(id=7, access_until=_utc_now_naive() - timedelta(days=1))
    alice_entry = {
        "node_id": 1,
        "client_name": "alice",
        "protocols": ["openvpn"],
        "files": [
            {
                "path": "/tmp/alice.ovpn",
                "label": "alice",
                "filename": "alice.ovpn",
                "vpn_type": "openvpn",
                "download_url": "https://sub.example.com/a",
            }
        ],
        "status": {
            "status": "active",
            "status_label": "Активна",
            "expires_at": None,
            "expires_label": "Бессрочно",
            "traffic_used_bytes": 0,
            "traffic_limit_bytes": None,
            "traffic_label": "0 B / ∞",
        },
    }
    bob_entry = {
        "node_id": 2,
        "client_name": "bob",
        "protocols": ["wireguard"],
        "files": [
            {
                "path": "/tmp/bob.conf",
                "label": "bob",
                "filename": "bob.conf",
                "vpn_type": "wireguard",
                "download_url": "https://sub.example.com/b",
            }
        ],
        "status": {
            "status": "blocked",
            "status_label": "Заблокирована",
            "expires_at": None,
            "expires_label": "Бессрочно",
            "traffic_used_bytes": 0,
            "traffic_limit_bytes": None,
            "traffic_label": "0 B / ∞",
        },
    }
    def fake_entries_for_node(_db, **kwargs):
        return [alice_entry] if kwargs["node_id"] == 1 else [bob_entry]

    with (
        patch("app.services.client_portal.resolve_portal_base_url", return_value="https://sub.example.com"),
        patch("app.services.client_portal.ensure_portal_user", return_value=expired_user),
        patch("app.services.client_portal._owned_portal_targets", return_value=[(1, "alice"), (2, "bob")]),
        patch("app.services.client_portal._build_node_portal_entries", side_effect=fake_entries_for_node),
        patch(
            "app.services.client_portal._portal_node_info",
            return_value={1: portal.PortalNodeInfo("A-node", False), 2: portal.PortalNodeInfo("B-node", False)},
        ),
        patch("app.services.feature_guards.get_feature_service") as feats,
    ):
        feats.return_value.is_enabled.side_effect = lambda key: key == "unlock_codes"
        payload = portal.build_user_portal_payload(
            db,
            UserPortalToken(id=3, token="usr", user_id=7, revoked_at=None),
        )

    assert payload["kind"] == "user"
    assert [n["node_id"] for n in payload["nodes"]] == [1, 2]
    alice = payload["nodes"][0]["clients"][0]
    bob = payload["nodes"][1]["clients"][0]
    assert alice["client_name"] == "alice"
    assert alice["status"]["status"] == "expired"
    assert alice["status"]["status_label"] == "Истекла"
    assert bob["status"]["status"] == "blocked"


def test_user_payload_batches_profile_files_and_policies_per_node():
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import Node, NodeStatus, User, UserRole

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    node = Node(
        name="vpn-1",
        host="10.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    user = User(username="owner", password_hash="x", role=UserRole.user, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(node)
    db.refresh(user)
    for name in ("a", "b", "c"):
        db.add(
            VpnConfig(
                node_id=node.id,
                client_name=name,
                vpn_type=VpnType.openvpn,
                owner_id=user.id,
            )
        )
    db.commit()

    class CountingAdapter:
        def __init__(self):
            self.batch_calls = 0
            self.single_calls = 0

        def get_profile_files(self, client_name, vpn_type):
            self.single_calls += 1
            return [{"protocol": "openvpn", "variant": "vpn", "path": f"/p/{client_name}.ovpn", "filename": "c.ovpn"}]

        def get_profile_files_batch(self, clients):
            self.batch_calls += 1
            return {
                profile_files_batch_key(client_name, vpn_type): [
                    {"protocol": "openvpn", "variant": "vpn", "path": f"/p/{client_name}.ovpn", "filename": "c.ovpn"}
                ]
                for client_name, vpn_type in clients
            }

        def read_config_file(self, _filename):
            return ""

    adapter = CountingAdapter()
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", _capture)
    try:
        with (
            patch("app.services.client_portal.resolve_portal_base_url", return_value="https://portal.example.com"),
            patch("app.services.client_portal.ensure_portal_user", return_value=user),
            patch("app.services.client_portal.get_adapter_for_node", return_value=adapter),
            patch("app.services.client_portal._portal_brand_title", return_value="VPN"),
            patch("app.services.portal_app_links.get_effective_app_links", return_value={}),
            patch("app.services.feature_guards.get_feature_service") as feats,
        ):
            feats.return_value.is_enabled.return_value = True
            payload = portal.build_user_portal_payload(
                db,
                UserPortalToken(id=1, token="usr", user_id=user.id, revoked_at=None),
            )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", _capture)

    assert [c["client_name"] for c in payload["nodes"][0]["clients"]] == ["a", "b", "c"]
    assert adapter.batch_calls == 1
    assert adapter.single_calls == 0
    assert len(statements) <= 12, statements


def test_redeem_public_portal_code_user_retries_next_owned_client():
    user_token = UserPortalToken(id=3, token="usr", user_id=7, revoked_at=None)
    fixed_until = datetime(2030, 1, 8, 12, 30)
    user = MagicMock(id=7, access_until=fixed_until)
    with (
        patch("app.services.client_portal._owned_portal_targets", return_value=[(1, "alice"), (2, "bob")]),
        patch("app.services.client_portal.ensure_portal_user", return_value=user),
        patch("app.services.unlock_codes.redeem_unlock_code") as redeem,
    ):
        redeem.side_effect = [
            ValueError(unlock_codes._REDEEM_PROTOCOL_MISMATCH_MESSAGE),
            {
                "grant_days": 7,
                "protocols_applied": ["openvpn"],
                "access_until_by_protocol": {"openvpn": fixed_until.isoformat()},
            },
        ]
        result = portal.redeem_public_portal_code(
            MagicMock(),
            portal.PortalTokenResolution(kind="user", user_row=user_token),
            code="ABCD-EFGH-IJKL",
        )

    assert redeem.call_count == 2
    assert [call.kwargs["user_id"] for call in redeem.call_args_list] == [7, 7]
    assert result["access_until"] == fixed_until.isoformat()
    assert result["protocols_applied"] == ["openvpn"]


def test_redeem_public_portal_code_user_reports_manual_block_when_no_profile_left():
    user_token = UserPortalToken(id=3, token="usr", user_id=7, revoked_at=None)
    with (
        patch("app.services.client_portal._owned_portal_targets", return_value=[(1, "alice")]),
        patch("app.services.unlock_codes.redeem_unlock_code") as redeem,
    ):
        redeem.side_effect = ValueError(unlock_codes._REDEEM_MANUAL_BLOCK_MESSAGE)
        with pytest.raises(ValueError) as excinfo:
            portal.redeem_public_portal_code(
                MagicMock(),
                portal.PortalTokenResolution(kind="user", user_row=user_token),
                code="ABCD-EFGH-IJKL",
            )

    assert str(excinfo.value) == unlock_codes._REDEEM_MANUAL_BLOCK_MESSAGE


def test_admin_user_portal_get_link_route_is_read_only():
    app = FastAPI()
    app.include_router(client_portal_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: MagicMock(id=1, username="admin")

    with (
        patch("app.routers.client_portal.get_feature_service") as feats,
        patch("app.routers.client_portal._require_portal_domain"),
        patch("app.routers.client_portal.ensure_portal_user"),
        patch(
            "app.routers.client_portal._active_user_token",
            return_value=UserPortalToken(id=1, token="usr", user_id=9, revoked_at=None),
        ),
        patch("app.routers.client_portal.get_or_create_user_portal_token") as create_link,
        patch(
            "app.routers.client_portal.user_link_response",
            return_value={"kind": "user", "token": "usr", "user_id": 9, "url": "https://sub.example.com/p/usr", "revoked": False},
        ),
    ):
        feats.return_value.is_enabled.return_value = True
        with TestClient(app) as client:
            resp = client.get("/api/portal/users/9/link")

    assert resp.status_code == 200
    assert resp.json()["user_id"] == 9
    create_link.assert_not_called()


def test_admin_user_portal_get_link_returns_404_without_token():
    app = FastAPI()
    app.include_router(client_portal_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: MagicMock(id=1, username="admin")

    with (
        patch("app.routers.client_portal.get_feature_service") as feats,
        patch("app.routers.client_portal._require_portal_domain"),
        patch("app.routers.client_portal.ensure_portal_user"),
        patch("app.routers.client_portal._active_user_token", return_value=None),
        patch("app.routers.client_portal.get_or_create_user_portal_token") as create_link,
    ):
        feats.return_value.is_enabled.return_value = True
        with TestClient(app) as client:
            resp = client.get("/api/portal/users/9/link")

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Ссылка портала ещё не создана"
    create_link.assert_not_called()


def test_admin_user_portal_revoke_route_uses_user_id():
    app = FastAPI()
    app.include_router(client_portal_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: MagicMock(id=1, username="admin")

    with (
        patch("app.routers.client_portal.get_feature_service") as feats,
        patch("app.routers.client_portal.ensure_portal_user"),
        patch("app.routers.client_portal.revoke_user_portal_token") as revoke_link,
    ):
        feats.return_value.is_enabled.return_value = True
        with TestClient(app) as client:
            resp = client.post("/api/portal/users/9/revoke")

    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "user_id": 9}
    assert revoke_link.call_args.kwargs["user_id"] == 9


def test_portal_protocol_prefers_file_protocol_over_db_vpn_type():
    cfg = MagicMock()
    cfg.vpn_type = VpnType.wireguard
    assert portal._portal_protocol_for_file({"protocol": "amneziawg"}, cfg) == "amneziawg"
    assert portal._portal_protocol_for_file({"protocol": "wireguard"}, cfg) == "wireguard"
    assert portal._portal_protocol_for_file({}, cfg) == "wireguard"


_AZ_ONLY_POLICY = {
    "routes": ["az"],
    "protocols": ["openvpn", "wireguard", "amneziawg", "amneziawg2"],
    "openvpn_groups": ["udp_tcp", "udp", "tcp"],
}

_AZ_OPENBOX_PATH = "/client/openvpn/antizapret/AZ-OpenBox.ovpn"
_VPN_OPENBOX_PATH = "/client/openvpn/vpn/VPN-OpenBox.ovpn"


def _openbox_openvpn_files() -> list[dict]:
    return [
        {
            "protocol": "openvpn",
            "variant": "antizapret",
            "path": _AZ_OPENBOX_PATH,
            "filename": "AZ-OpenBox.ovpn",
        },
        {
            "protocol": "openvpn",
            "variant": "vpn",
            "path": _VPN_OPENBOX_PATH,
            "filename": "VPN-OpenBox.ovpn",
        },
    ]


def _openbox_cfg(*, owner_id: int | None) -> MagicMock:
    cfg = MagicMock()
    cfg.id = 7
    cfg.node_id = 3
    cfg.client_name = "OpenBox"
    cfg.vpn_type = VpnType.openvpn
    cfg.owner_id = owner_id
    return cfg


def _portal_db_for_list_and_download(*, configs: list, node: MagicMock, owner=None):
    """MagicMock db: VpnConfig → configs; Node → node; User via db.get."""
    db = MagicMock()

    def query_side_effect(model):
        q = MagicMock()
        name = getattr(model, "__name__", "")
        if name == "VpnConfig" or model is VpnConfig:
            q.filter.return_value.all.return_value = configs
            return q
        if name == "Node" or model is type(node):
            q.filter.return_value.first.return_value = node
            return q
        q.filter.return_value.first.return_value = owner
        q.filter.return_value.all.return_value = []
        return q

    db.query.side_effect = query_side_effect
    if owner is not None:
        db.get.side_effect = lambda model, pk: owner if pk == getattr(owner, "id", None) else None
    else:
        db.get.return_value = None
    return db


def test_read_client_portal_profile_rejects_vpn_via_owner_visibility():
    """Download allowlist comes from real _list_files_for_configs (no stub)."""
    from app.models import User, UserRole
    from app.services.vpn_profile_visibility import policy_to_json

    owner = User(
        id=5,
        username="bob",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        visible_vpn_profiles=policy_to_json(_AZ_ONLY_POLICY),
    )
    cfg = _openbox_cfg(owner_id=5)
    adapter = MagicMock()
    adapter.get_profile_files_batch.return_value = {
        profile_files_batch_key(cfg.client_name, cfg.vpn_type): _openbox_openvpn_files()
    }
    node = MagicMock()
    db = _portal_db_for_list_and_download(configs=[cfg], node=node, owner=owner)

    with (
        patch("app.services.client_portal.get_adapter_for_node", return_value=adapter),
        patch("app.services.feature_guards.get_feature_service") as feats,
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]),
        patch(
            "app.services.client_portal.read_profile_files_for_delivery",
            return_value=[b"client\n"],
        ) as read_file,
    ):
        feats.return_value.is_enabled.return_value = True
        with pytest.raises(HTTPException) as hidden:
            portal._read_client_portal_profile(
                db,
                node_id=3,
                client_name="OpenBox",
                path=_VPN_OPENBOX_PATH,
            )
        assert hidden.value.status_code == 404
        read_file.assert_not_called()

        filename, content = portal._read_client_portal_profile(
            db,
            node_id=3,
            client_name="OpenBox",
            path=_AZ_OPENBOX_PATH,
        )
    assert content == b"client\n"
    assert "AZ" in filename or filename.endswith(".ovpn")


def test_read_client_portal_profile_rejects_vpn_for_orphan_default_az_only():
    cfg = _openbox_cfg(owner_id=None)
    adapter = MagicMock()
    adapter.get_profile_files_batch.return_value = {
        profile_files_batch_key(cfg.client_name, cfg.vpn_type): _openbox_openvpn_files()
    }
    node = MagicMock()
    db = _portal_db_for_list_and_download(configs=[cfg], node=node, owner=None)

    with (
        patch("app.services.client_portal.get_adapter_for_node", return_value=adapter),
        patch("app.services.feature_guards.get_feature_service") as feats,
        patch("app.services.client_portal.get_default_visible_vpn_profiles", return_value=_AZ_ONLY_POLICY),
        patch(
            "app.services.client_portal.feature_flags_from_service",
            return_value={"openvpn": True, "wireguard": True, "amneziawg": True, "awg2": True},
        ),
    ):
        feats.return_value.is_enabled.return_value = True
        with pytest.raises(HTTPException) as hidden:
            portal._read_client_portal_profile(
                db,
                node_id=3,
                client_name="OpenBox",
                path=_VPN_OPENBOX_PATH,
            )
    assert hidden.value.status_code == 404


def test_list_files_hides_wireguard_when_feature_disabled():
    db = MagicMock()
    cfg = MagicMock()
    cfg.id = 7
    cfg.node_id = 3
    cfg.client_name = "test1"
    cfg.vpn_type = VpnType.wireguard
    cfg.owner_id = None
    adapter = MagicMock()
    adapter.get_profile_files_batch.return_value = {
        profile_files_batch_key("test1", VpnType.wireguard): [
            {
                "protocol": "wireguard",
                "variant": "vpn",
                "path": "/client/wireguard/vpn/a-wg.conf",
                "filename": "a-wg.conf",
            },
            {
                "protocol": "amneziawg",
                "variant": "vpn",
                "path": "/client/amneziawg/vpn/a-am.conf",
                "filename": "a-am.conf",
            },
        ]
    }
    node = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = node

    def feat_enabled(key: str) -> bool:
        return key != "wireguard"

    with (
        patch("app.services.client_portal.get_adapter_for_node", return_value=adapter) as get_adapter,
        patch("app.services.feature_guards.get_feature_service") as feats,
        patch(
            "app.services.client_portal.get_default_visible_vpn_profiles",
            return_value={
                "routes": ["az", "vpn"],
                "protocols": ["openvpn", "wireguard", "amneziawg", "amneziawg2"],
                "openvpn_groups": ["udp_tcp", "udp", "tcp"],
            },
        ),
    ):
        feats.return_value.is_enabled.side_effect = feat_enabled
        files = portal._list_files_for_configs(db, [cfg])

    get_adapter.assert_called_once_with(node)
    assert [f["vpn_type"] for f in files] == ["amneziawg"]
    assert files[0]["filename"].startswith("AWG-")


def test_collect_access_policies_lowercases_wg_client_name():
    from app.models import AmneziaWg2AccessPolicy, WgAccessPolicy

    db = MagicMock()
    filter_calls: list[tuple[str, tuple]] = []

    def make_query(model):
        q = MagicMock()

        def filter_(*args, **kwargs):
            filter_calls.append((model.__name__, args))
            return q

        q.filter.side_effect = filter_
        q.first.return_value = None
        return q

    db.query.side_effect = make_query
    portal._collect_access_policies(
        db,
        node_id=1,
        client_name="Alice",
        protocols={"wireguard", "amneziawg2"},
    )

    names: list[tuple[str, str]] = []
    for model_name, args in filter_calls:
        for expr in args:
            right = getattr(expr, "right", None)
            value = getattr(right, "value", None)
            if isinstance(value, str):
                names.append((model_name, value))
    assert ("WgAccessPolicy", "alice") in names
    assert ("AmneziaWg2AccessPolicy", "alice") in names
    assert WgAccessPolicy.__name__ in {m for m, _ in filter_calls}
    assert AmneziaWg2AccessPolicy.__name__ in {m for m, _ in filter_calls}


def _user_entry(node_id: int, client_name: str, *, with_files: bool = True, status: str = "active") -> dict:
    files = (
        [
            {
                "path": f"/tmp/{client_name}.conf",
                "label": f"{client_name} WireGuard",
                "filename": f"{client_name}.conf",
                "vpn_type": "wireguard",
                "download_url": f"https://portal.example.com/{client_name}",
            }
        ]
        if with_files
        else []
    )
    return {
        "node_id": node_id,
        "client_name": client_name,
        "protocols": ["wireguard"] if with_files else [],
        "files": files,
        "status": {"status": status, "status_label": status},
    }


def _run_user_payload(targets, entries: dict, labels: dict, offline=(), calls: list | None = None) -> dict:
    info = {node_id: portal.PortalNodeInfo(label, node_id in offline) for node_id, label in labels.items()}

    def fake_node_entries(_db, **kwargs):
        node_id = kwargs["node_id"]
        client_names = kwargs["client_names"]
        if calls is not None:
            calls.extend((node_id, name) for name in client_names)
        out = []
        for client_name in client_names:
            value = entries[(node_id, client_name)]
            if callable(value):
                value = value()
            if isinstance(value, Exception):
                raise value
            out.append(value)
        return out

    with (
        patch("app.services.client_portal.resolve_portal_base_url", return_value="https://portal.example.com"),
        patch("app.services.client_portal.ensure_portal_user", return_value=MagicMock(id=7, access_until=None)),
        patch("app.services.client_portal._owned_portal_targets", return_value=targets),
        patch("app.services.client_portal._portal_node_info", return_value=info),
        patch("app.services.client_portal._build_node_portal_entries", side_effect=fake_node_entries),
        patch("app.services.client_portal._apply_user_subscription_status", side_effect=lambda status, _u: status),
        patch("app.services.client_portal._portal_brand_title", return_value="VPN"),
        patch("app.services.portal_app_links.get_effective_app_links", return_value={}),
        patch("app.services.feature_guards.get_feature_service") as feats,
    ):
        feats.return_value.is_enabled.return_value = True
        return portal.build_user_portal_payload(
            MagicMock(),
            UserPortalToken(id=3, token="usr", user_id=7, revoked_at=None),
        )


def test_user_payload_groups_clients_by_node_sorted_by_label():
    payload = _run_user_payload(
        targets=[(1, "bob"), (1, "alice"), (2, "carol")],
        entries={
            (1, "bob"): _user_entry(1, "bob"),
            (1, "alice"): _user_entry(1, "alice"),
            (2, "carol"): _user_entry(2, "carol"),
        },
        labels={1: "Финляндия", 2: "Германия"},
    )
    assert "clients" not in payload
    assert [n["label"] for n in payload["nodes"]] == ["Германия", "Финляндия"]
    assert [n["node_id"] for n in payload["nodes"]] == [2, 1]
    assert [c["client_name"] for c in payload["nodes"][1]["clients"]] == ["alice", "bob"]
    assert set(payload["nodes"][0].keys()) == {"node_id", "label", "clients"}


def test_user_payload_drops_clients_without_files_and_empty_nodes():
    payload = _run_user_payload(
        targets=[(1, "a"), (1, "b"), (2, "c")],
        entries={
            (1, "a"): _user_entry(1, "a"),
            (1, "b"): _user_entry(1, "b", with_files=False),
            (2, "c"): _user_entry(2, "c", with_files=False),
        },
        labels={1: "NL", 2: "DE"},
    )
    assert [n["node_id"] for n in payload["nodes"]] == [1]
    assert [c["client_name"] for c in payload["nodes"][0]["clients"]] == ["a"]


def test_user_payload_skips_failing_nodes():
    payload = _run_user_payload(
        targets=[(1, "gone"), (2, "down"), (3, "ok")],
        entries={
            (1, "gone"): HTTPException(status_code=404, detail="Узел не найден"),
            (2, "down"): RuntimeError("connection refused"),
            (3, "ok"): _user_entry(3, "ok"),
        },
        labels={2: "DE", 3: "NL"},
    )
    assert [n["node_id"] for n in payload["nodes"]] == [3]


def test_user_payload_caps_node_request_timeout_only_inside_portal():
    seen: list = []

    def entry():
        seen.append(node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read)
        return _user_entry(1, "a")

    payload = _run_user_payload(targets=[(1, "a")], entries={(1, "a"): entry}, labels={1: "DE"})

    assert seen == [10.0]
    assert portal.PORTAL_NODE_TIMEOUT_SECONDS == 10.0
    assert [n["node_id"] for n in payload["nodes"]] == [1]
    assert node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read == node_adapter.HTTP_TIMEOUT


def test_portal_download_caps_node_request_timeout():
    seen: list = []

    def fake_list(_db, _configs):
        seen.append(node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read)
        return [{"path": "/tmp/alice.conf"}]

    def fake_read(_adapter, _paths, _hosts):
        seen.append(node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read)
        return ["[Interface]\n"]

    with (
        patch("app.services.client_portal._list_files_for_configs", side_effect=fake_list),
        patch("app.services.client_portal._adapter_for_node_id", return_value=MagicMock()),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]),
        patch("app.services.client_portal.read_profile_files_for_delivery", side_effect=fake_read),
    ):
        _filename, content = portal._read_client_portal_profile(
            MagicMock(),
            node_id=1,
            client_name="alice",
            path="/tmp/alice.conf",
        )

    assert content == "[Interface]\n"
    assert seen == [10.0, 10.0]
    assert node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read == node_adapter.HTTP_TIMEOUT


def test_user_payload_logs_traceback_only_for_unexpected_errors(caplog):
    from app.services.ssh_tunnel_pool import SshTunnelError

    caplog.set_level("WARNING", logger="app.services.client_portal")
    _run_user_payload(
        targets=[(1, "a"), (2, "b"), (3, "c")],
        entries={
            (1, "a"): HTTPException(status_code=502, detail="secret-host 10.0.0.1"),
            (2, "b"): KeyError("secret-key"),
            (3, "c"): SshTunnelError("ssh_unreachable", "secret-ssh 10.0.0.2"),
        },
        labels={1: "DE", 2: "NL", 3: "FI"},
    )
    records = {r.getMessage().split("node_id=")[1].split()[0]: r for r in caplog.records}
    assert not records["1"].exc_info
    assert records["2"].exc_info
    assert not records["3"].exc_info
    assert "SshTunnelError" in records["3"].getMessage()
    assert "HTTPException" in records["1"].getMessage()
    assert "KeyError" in records["2"].getMessage()
    for record in caplog.records:
        assert "secret" not in record.getMessage()


def test_portal_node_label_falls_back_to_name():
    from app.models import Node

    assert portal.portal_node_label(Node(name="vpn-1", portal_label=None)) == "vpn-1"
    assert portal.portal_node_label(Node(name="vpn-1", portal_label="   ")) == "vpn-1"
    assert portal.portal_node_label(Node(name="vpn-1", portal_label=" NL ")) == "NL"


def test_portal_node_info_loads_rows():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.models import Node, NodeStatus

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        for name, label, node_status in (
            ("vpn-1", "Нидерланды", NodeStatus.unknown),
            ("vpn-2", None, NodeStatus.offline),
        ):
            session.add(
                Node(
                    name=name,
                    portal_label=label,
                    host="10.0.0.1",
                    port=9100,
                    api_key_hash="h",
                    api_key_encrypted="e",
                    status=node_status,
                    node_metadata="{}",
                )
            )
        session.commit()
        ids = [n.id for n in session.query(Node).order_by(Node.id).all()]
        assert portal._portal_node_info(session, ids) == {
            ids[0]: portal.PortalNodeInfo("Нидерланды", False),
            ids[1]: portal.PortalNodeInfo("vpn-2", True),
        }
        assert portal._portal_node_info(session, []) == {}
    finally:
        session.close()
        engine.dispose()


def test_link_response_includes_expires_at():
    db = MagicMock()
    setting = MagicMock()
    setting.value = "30"
    db.query.return_value.filter.return_value.first.return_value = setting
    created_at = datetime(2026, 1, 1, 12, 0)
    token = ClientPortalToken(
        token="XxYy",
        node_id=1,
        client_name="bob",
        created_at=created_at,
        revoked_at=None,
    )
    with patch("app.services.client_portal.portal_page_url", return_value="https://sub.example.com/p/XxYy"):
        payload = portal.link_response(db, token)

    assert payload["expires_at"] == (created_at + timedelta(days=30)).isoformat() + "Z"


def test_link_response_expires_at_none_when_ttl_disabled():
    db = MagicMock()
    setting = MagicMock()
    setting.value = "0"
    db.query.return_value.filter.return_value.first.return_value = setting
    token = UserPortalToken(
        token="usr",
        user_id=7,
        created_at=datetime(2020, 1, 1),
        revoked_at=None,
    )
    with patch("app.services.client_portal.portal_page_url", return_value="https://sub.example.com/p/usr"):
        payload = portal.user_link_response(db, token)

    assert payload["expires_at"] is None


def test_portal_file_entries_expose_opaque_id_not_absolute_path():
    files = portal._portal_file_entries(
        base="https://sub.example.com",
        token="tok",
        node_id=1,
        files_meta=[
            {
                "path": "/srv/antizapret/client/openvpn/AZ-test.ovpn",
                "label": "AZ-test",
                "filename": "AZ-test.ovpn",
                "vpn_type": "openvpn",
            }
        ],
    )

    entry = files[0]
    assert "path" not in entry
    assert entry["file_id"] == portal._portal_file_id(1, "/srv/antizapret/client/openvpn/AZ-test.ovpn")
    assert f"file_id={entry['file_id']}" in entry["download_url"]
    assert "node_id=" not in entry["download_url"]
    assert "client_name=" not in entry["download_url"]
    assert "/srv" not in entry["download_url"]


def test_portal_file_entries_expose_client_name_and_transport_when_known():
    files = portal._portal_file_entries(
        base="https://sub.example.com",
        token="tok",
        node_id=1,
        files_meta=[
            {
                "path": "/c/openvpn/antizapret-udp/a.ovpn",
                "label": "AZ-work-udp-udp.ovpn",
                "filename": "AZ-work-udp-udp.ovpn",
                "vpn_type": "openvpn",
                "client_name": "work-udp",
                "transport": "udp",
            },
            {
                "path": "/c/wireguard/vpn/a-wg.conf",
                "label": "WG-VPN-work.conf",
                "filename": "WG-VPN-work.conf",
                "vpn_type": "wireguard",
                "client_name": "work",
            },
        ],
    )

    assert files[0]["client_name"] == "work-udp"
    assert files[0]["transport"] == "udp"
    assert files[1]["client_name"] == "work"
    assert "transport" not in files[1]


def test_list_files_reports_transport_independent_of_client_name():
    db = MagicMock()
    cfg = MagicMock()
    cfg.id = 7
    cfg.node_id = 3
    cfg.client_name = "work-udp"
    cfg.vpn_type = VpnType.openvpn
    cfg.owner_id = None
    adapter = MagicMock()
    adapter.get_profile_files_batch.return_value = {
        profile_files_batch_key("work-udp", VpnType.openvpn): [
            {
                "protocol": "openvpn",
                "variant": variant,
                "path": f"/client/openvpn/{variant}/{variant}-work-udp.ovpn",
                "filename": f"{variant}-work-udp.ovpn",
            }
            for variant in ("antizapret", "antizapret-udp", "antizapret-tcp")
        ]
    }
    db.query.return_value.filter.return_value.first.return_value = MagicMock()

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
    ):
        feats.return_value.is_enabled.return_value = True
        files = portal._list_files_for_configs(db, [cfg])

    assert [f["transport"] for f in files] == ["both", "udp", "tcp"]
    assert {f["client_name"] for f in files} == {"work-udp"}
    assert [f["filename"] for f in files] == ["AZ-work-udp.ovpn", "AZ-work-udp-udp.ovpn", "AZ-work-udp-tcp.ovpn"]


def _portal_files_db():
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = []
    return db


def test_read_client_portal_profile_downloads_by_file_id():
    path = "/srv/antizapret/client/openvpn/AZ-test.ovpn"
    db = _portal_files_db()
    with (
        patch("app.services.client_portal._list_files_for_configs", return_value=[{"path": path}]),
        patch("app.services.client_portal._adapter_for_node_id", return_value=MagicMock()),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]),
        patch(
            "app.services.client_portal.read_profile_files_for_delivery",
            return_value=[b"client\n"],
        ) as read_file,
    ):
        filename, content = portal._read_client_portal_profile(
            db,
            node_id=1,
            client_name="alice",
            file_id=portal._portal_file_id(1, path),
        )

    assert content == b"client\n"
    assert filename.endswith(".ovpn")
    read_file.assert_called_once()
    assert read_file.call_args.args[1] == [path]


def test_portal_single_file_delivery_goes_through_the_batch_reader():
    path = "/srv/antizapret/client/openvpn/AZ-test.ovpn"
    db = _portal_files_db()
    with (
        patch("app.services.client_portal._list_files_for_configs", return_value=[{"path": path}]),
        patch("app.services.client_portal._adapter_for_node_id", return_value=MagicMock()),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=["198.51.100.7"]),
        patch(
            "app.services.client_portal.read_profile_files_for_delivery",
            return_value=[b"client\n"],
        ) as read_files,
    ):
        filename, content = portal._read_client_portal_profile(
            db,
            node_id=1,
            client_name="alice",
            path=path,
        )

    assert content == b"client\n"
    assert filename.endswith(".ovpn")
    read_files.assert_called_once()
    assert read_files.call_args.args[1] == [path]
    assert read_files.call_args.args[2] == ["198.51.100.7"]


@pytest.mark.parametrize("file_id", ["f_deadbeefdeadbeefdeadbeef", portal._portal_file_id(1, "/srv/other/client.conf")])
def test_read_client_portal_profile_rejects_foreign_or_forged_file_id(file_id):
    db = _portal_files_db()
    with (
        patch("app.services.client_portal._list_files_for_configs", return_value=[{"path": "/srv/own/client.conf"}]),
        patch("app.services.client_portal.read_profile_files_for_delivery") as read_file,
    ):
        with pytest.raises(HTTPException) as exc:
            portal._read_client_portal_profile(
                db,
                node_id=1,
                client_name="alice",
                file_id=file_id,
            )

    assert exc.value.status_code == 404
    read_file.assert_not_called()


# --- G2: downloads resolve strictly inside the token scope -------------------


_PORTAL_DOWNLOAD_PATHS = {
    1: "/srv/antizapret/client/alice.conf",
    2: "/srv/antizapret/client/bob.conf",
    3: "/srv/antizapret/client/eve.conf",
}


def _portal_download_db():
    """Real session: alice@1 and bob@2 belong to owner, eve@3 to a stranger."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import User, UserRole

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    owner = User(username="owner", password_hash="x", role=UserRole.user, is_active=True)
    stranger = User(username="stranger", password_hash="x", role=UserRole.user, is_active=True)
    db.add_all([owner, stranger])
    db.commit()
    db.add_all(
        [
            VpnConfig(node_id=1, client_name="alice", vpn_type=VpnType.wireguard, owner_id=owner.id),
            VpnConfig(node_id=2, client_name="bob", vpn_type=VpnType.wireguard, owner_id=owner.id),
            VpnConfig(node_id=3, client_name="eve", vpn_type=VpnType.wireguard, owner_id=stranger.id),
        ]
    )
    db.commit()
    return db, owner


@pytest.fixture()
def portal_download_db():
    db, owner = _portal_download_db()
    try:
        yield db, owner
    finally:
        db.close()


@contextlib.contextmanager
def _portal_download_patches():
    def fake_list(_db, configs):
        return [{"path": _PORTAL_DOWNLOAD_PATHS[configs[0].node_id]}]

    def fake_read(_adapter, paths, _hosts):
        return [f"content:{paths[0]}".encode()]

    with (
        patch("app.services.client_portal._list_files_for_configs", side_effect=fake_list),
        patch("app.services.client_portal._adapter_for_node_id", return_value=MagicMock()),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]),
        patch("app.services.client_portal.read_profile_files_for_delivery", side_effect=fake_read) as read_file,
    ):
        yield read_file


def _user_resolution(user_id: int) -> portal.PortalTokenResolution:
    return portal.PortalTokenResolution(
        kind="user",
        user_row=UserPortalToken(id=1, token="usr", user_id=user_id, revoked_at=None),
    )


def _client_resolution() -> portal.PortalTokenResolution:
    return portal.PortalTokenResolution(
        kind="client",
        client_row=ClientPortalToken(id=1, token="c_tok", node_id=1, client_name="alice", revoked_at=None),
    )


def test_user_portal_download_resolves_file_id_without_client_hints(portal_download_db):
    db, owner = portal_download_db
    path = _PORTAL_DOWNLOAD_PATHS[2]

    with _portal_download_patches() as read_file:
        filename, content = portal.read_portal_profile(
            db,
            _user_resolution(owner.id),
            file_id=portal._portal_file_id(2, path),
        )

    assert content == f"content:{path}".encode()
    assert filename
    read_file.assert_called_once()
    assert read_file.call_args.args[1] == [path]


def test_user_portal_download_refuses_file_of_foreign_client(portal_download_db):
    db, owner = portal_download_db

    with _portal_download_patches() as read_file:
        with pytest.raises(HTTPException) as exc:
            portal.read_portal_profile(
                db,
                _user_resolution(owner.id),
                file_id=portal._portal_file_id(3, _PORTAL_DOWNLOAD_PATHS[3]),
            )
        with pytest.raises(HTTPException) as hinted:
            portal.read_portal_profile(
                db,
                _user_resolution(owner.id),
                file_id=portal._portal_file_id(3, _PORTAL_DOWNLOAD_PATHS[3]),
                node_id=3,
                client_name="eve",
            )

    assert exc.value.status_code == hinted.value.status_code == 404
    read_file.assert_not_called()


def test_client_portal_download_ignores_query_node_and_client(portal_download_db):
    db, _owner = portal_download_db
    own_path = _PORTAL_DOWNLOAD_PATHS[1]

    with _portal_download_patches():
        _filename, content = portal.read_portal_profile(
            db,
            _client_resolution(),
            file_id=portal._portal_file_id(1, own_path),
            node_id=2,
            client_name="bob",
        )

    assert content == f"content:{own_path}".encode()


def test_client_portal_download_refuses_other_clients_file_with_hints(portal_download_db):
    db, _owner = portal_download_db

    with _portal_download_patches() as read_file:
        with pytest.raises(HTTPException) as exc:
            portal.read_portal_profile(
                db,
                _client_resolution(),
                file_id=portal._portal_file_id(2, _PORTAL_DOWNLOAD_PATHS[2]),
                node_id=2,
                client_name="bob",
            )

    assert exc.value.status_code == 404
    read_file.assert_not_called()


def test_same_path_on_two_servers_downloads_from_the_chosen_one(portal_download_db):
    """AWG 2.0 paths of one client are equal on every node, so the id must name the node."""
    db, owner = portal_download_db
    path = "/srv/awg2/antizapret/antizapret-alice-am.conf"
    adapters = {1: "server-1", 2: "server-2"}

    with (
        patch("app.services.client_portal._list_files_for_configs", return_value=[{"path": path}]),
        patch("app.services.client_portal._adapter_for_node_id", side_effect=lambda _db, node_id: adapters[node_id]),
        patch("app.services.client_portal.load_node_remote_hosts", return_value=[]),
        patch(
            "app.services.client_portal.read_profile_files_for_delivery",
            side_effect=lambda adapter, _paths, _hosts: [adapter],
        ),
    ):
        for node_id, server in adapters.items():
            _filename, content = portal.read_portal_profile(
                db, _user_resolution(owner.id), file_id=portal._portal_file_id(node_id, path)
            )
            assert content == server
        legacy = portal._legacy_portal_file_id(path)
        assert portal.read_portal_profile(db, _client_resolution(), file_id=legacy)[1] == "server-1"
        with pytest.raises(HTTPException):
            portal.read_portal_profile(db, _user_resolution(owner.id), file_id=legacy)


# --- G3: same-origin guard on public portal writes --------------------------

_CROSS_SITE_WRITE_HEADERS = [
    {"Origin": "https://evil.example.com"},
    {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
]

_SAME_ORIGIN_WRITE_HEADERS = [
    {},
    {"Origin": "https://sub.example.com"},
    {"Origin": "https://sub.example.com:443", "Sec-Fetch-Site": "same-origin"},
]


@pytest.mark.parametrize("headers", _CROSS_SITE_WRITE_HEADERS)
def test_public_portal_writes_reject_cross_site_browser(public_client, headers):
    token_row = portal.PortalTokenResolution(
        kind="user",
        user_row=UserPortalToken(id=1, token="tok", user_id=7, revoked_at=None),
    )
    with (
        patch("app.routers.public_portal.get_feature_service"),
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service"),
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row) as get_token,
        patch("app.routers.public_portal.redeem_public_portal_code") as redeem,
    ):
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        redeem_resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com", **headers},
        )
        dismiss_resp = public_client.post(
            "/api/public/portal/tok/banner/dismiss",
            headers={"Host": "sub.example.com", **headers},
        )

    assert redeem_resp.status_code == 403
    assert dismiss_resp.status_code == 403
    get_token.assert_not_called()
    redeem.assert_not_called()


@pytest.mark.parametrize("headers", _SAME_ORIGIN_WRITE_HEADERS)
def test_public_portal_writes_allow_same_origin_and_direct_clients(public_client, headers):
    token_row = portal.PortalTokenResolution(
        kind="user",
        user_row=UserPortalToken(id=1, token="tok", user_id=7, revoked_at=None),
    )
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service"),
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch(
            "app.routers.public_portal.redeem_public_portal_code",
            return_value={"grant_days": 7, "protocols_applied": [], "access_until": None},
        ),
        patch("app.routers.public_portal.clear_portal_banner"),
    ):
        feats.return_value.is_enabled.return_value = True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        redeem_resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com", **headers},
        )
        dismiss_resp = public_client.post(
            "/api/public/portal/tok/banner/dismiss",
            headers={"Host": "sub.example.com", **headers},
        )

    assert redeem_resp.status_code == 200
    assert dismiss_resp.status_code == 204


@pytest.fixture()
def status_db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import Node, NodeStatus

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(
        Node(
            id=1,
            name="vpn",
            host="vpn.example",
            port=9100,
            status=NodeStatus.online,
            is_local=False,
            node_kind="vpn",
            node_metadata="{}",
        )
    )
    db.commit()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _status_config(vpn_type: VpnType) -> SimpleNamespace:
    return SimpleNamespace(vpn_type=vpn_type, expires_at=None, cert_expires_at=None)


def test_build_portal_status_ignores_expired_or_unflagged_temp_block(status_db):
    from app.models import OpenVpnAccessPolicy

    now = _utc_now_naive()
    row = OpenVpnAccessPolicy(
        node_id=1,
        client_name="alice",
        is_temp_blocked=True,
        block_until=now - timedelta(days=1),
        block_reason="manual_temp",
    )
    status_db.add(row)
    status_db.commit()
    configs = [_status_config(VpnType.openvpn)]

    assert (
        portal.build_portal_status(
            status_db, node_id=1, client_name="alice", configs=configs
        )["status"]
        == "active"
    )

    row.is_temp_blocked = False
    row.block_until = now + timedelta(days=1)
    row.block_reason = None
    status_db.commit()
    assert (
        portal.build_portal_status(
            status_db, node_id=1, client_name="alice", configs=configs
        )["status"]
        == "active"
    )

    row.is_temp_blocked = True
    status_db.commit()
    assert (
        portal.build_portal_status(
            status_db, node_id=1, client_name="alice", configs=configs
        )["status"]
        == "blocked"
    )


def test_build_portal_status_uses_traffic_period_window(status_db):
    from app.models import OpenVpnAccessPolicy, UserTrafficSample, UserTrafficStatProtocol
    from app.services.traffic_limit import get_traffic_limit_period_bounds

    gib = 1024**3
    status_db.add(
        OpenVpnAccessPolicy(
            node_id=1,
            client_name="alice",
            traffic_limit_bytes=10 * gib,
            traffic_limit_period_days=30,
        )
    )
    status_db.add(
        UserTrafficStatProtocol(
            node_id=1,
            common_name="alice",
            protocol_type="openvpn",
            total_received=20 * gib,
            total_sent=0,
        )
    )
    period_start, _ = get_traffic_limit_period_bounds(30)
    start_naive = (
        period_start.replace(tzinfo=None) if period_start.tzinfo else period_start
    )
    status_db.add_all(
        [
            UserTrafficSample(
                node_id=1,
                common_name="alice",
                protocol_type="openvpn",
                delta_received=20 * gib,
                created_at=start_naive - timedelta(days=1),
            ),
            UserTrafficSample(
                node_id=1,
                common_name="alice",
                protocol_type="openvpn",
                delta_received=gib,
                created_at=start_naive + timedelta(hours=1),
            ),
        ]
    )
    status_db.commit()

    status = portal.build_portal_status(
        status_db,
        node_id=1,
        client_name="alice",
        configs=[_status_config(VpnType.openvpn)],
    )

    assert status["traffic_used_bytes"] == gib
    assert status["traffic_limit_bytes"] == 10 * gib
    assert status["status"] == "active"
    assert status["traffic_label"] == "1.00 GiB / 10.00 GiB"


def test_build_portal_status_mixed_protocols_compare_per_protocol(status_db):
    from app.models import (
        OpenVpnAccessPolicy,
        UserTrafficSample,
        UserTrafficStatProtocol,
        WgAccessPolicy,
    )
    from app.services.traffic_limit import get_traffic_limit_period_bounds

    gib = 1024**3
    status_db.add(
        OpenVpnAccessPolicy(
            node_id=1,
            client_name="Alice",
            traffic_limit_bytes=100 * gib,
            traffic_limit_period_days=30,
        )
    )
    status_db.add(
        WgAccessPolicy(
            node_id=1,
            client_name="alice",
            traffic_limit_bytes=50 * gib,
            traffic_limit_period_days=30,
        )
    )
    status_db.add(
        UserTrafficStatProtocol(
            node_id=1,
            common_name="alice",
            protocol_type="openvpn",
            total_received=0,
            total_sent=0,
        )
    )
    status_db.add(
        UserTrafficStatProtocol(
            node_id=1,
            common_name="alice",
            protocol_type="wireguard",
            total_received=0,
            total_sent=0,
        )
    )
    period_start, _ = get_traffic_limit_period_bounds(30)
    start_naive = (
        period_start.replace(tzinfo=None) if period_start.tzinfo else period_start
    )
    status_db.add_all(
        [
            UserTrafficSample(
                node_id=1,
                common_name="alice",
                protocol_type="openvpn",
                delta_received=60 * gib,
                created_at=start_naive + timedelta(hours=1),
            ),
            UserTrafficSample(
                node_id=1,
                common_name="alice",
                protocol_type="wireguard",
                delta_received=20 * gib,
                created_at=start_naive + timedelta(hours=1),
            ),
        ]
    )
    status_db.commit()
    configs = [_status_config(VpnType.openvpn), _status_config(VpnType.wireguard)]

    status = portal.build_portal_status(
        status_db, node_id=1, client_name="Alice", configs=configs
    )

    assert status["status"] == "active"
    assert status["traffic_used_bytes"] == 60 * gib
    assert status["traffic_limit_bytes"] == 100 * gib

    status_db.add(
        UserTrafficSample(
            node_id=1,
            common_name="alice",
            protocol_type="wireguard",
            delta_received=30 * gib,
            created_at=start_naive + timedelta(hours=2),
        )
    )
    status_db.commit()

    blocked = portal.build_portal_status(
        status_db, node_id=1, client_name="Alice", configs=configs
    )
    assert blocked["status"] == "blocked"
    assert blocked["traffic_used_bytes"] == 50 * gib
    assert blocked["traffic_limit_bytes"] == 50 * gib


def test_traffic_by_protocol_matches_client_name_case_insensitively(status_db):
    from app.models import OpenVpnAccessPolicy, UserTrafficStatProtocol

    status_db.add(OpenVpnAccessPolicy(node_id=1, client_name="Alice"))
    status_db.add(
        UserTrafficStatProtocol(
            node_id=1,
            common_name="alice",
            protocol_type="openvpn",
            total_received=1024,
            total_sent=2048,
        )
    )
    status_db.commit()

    status = portal.build_portal_status(
        status_db,
        node_id=1,
        client_name="Alice",
        configs=[_status_config(VpnType.openvpn)],
    )
    assert status["traffic_used_bytes"] == 3072


def test_public_portal_redeem_sanitizes_reconcile_warnings(public_client):
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    raw_warning = "reconcile: 1 сбой(ев), первый bob@7: node down"
    with (
        patch("app.routers.public_portal.get_feature_service") as feats,
        patch("app.routers.public_portal.assert_portal_host"),
        patch("app.routers.public_portal.ip_restriction_service") as ip_svc,
        patch("app.routers.public_portal.public_download_rate_limit_service"),
        patch("app.routers.public_portal.get_valid_portal_token", return_value=token_row),
        patch(
            "app.routers.public_portal.redeem_public_portal_code",
            return_value={
                "grant_days": 7,
                "protocols_applied": ["openvpn"],
                "access_until_by_protocol": {"openvpn": None},
                "access_until": None,
                "warnings": [raw_warning],
            },
        ),
        patch("app.routers.public_portal.log_action") as log_action,
        patch("app.routers.public_portal.settings") as settings_mock,
    ):
        settings_mock.audit_log_enabled = True
        feats.return_value.is_enabled.side_effect = lambda key: True
        ip_svc.get_client_ip.return_value = "198.51.100.1"
        resp = public_client.post(
            "/api/public/portal/tok/redeem",
            json={"code": "ABCD-EFGH-IJKL"},
            headers={"Host": "sub.example.com"},
        )

    assert resp.status_code == 200
    assert len(resp.json()["warnings"]) == 1
    assert "bob" not in resp.text
    assert "node down" not in resp.text
    warning_calls = [
        call for call in log_action.call_args_list
        if call.kwargs.get("action") == "portal_unlock_redeem_warning"
    ]
    assert len(warning_calls) == 1
    details = warning_calls[0].kwargs["details"]
    assert "warnings=1" in details
    assert "protocols=openvpn" in details
    assert "bob" not in details
    assert "node down" not in details


def test_redeem_public_portal_code_sanitizes_raw_warnings():
    token_row = ClientPortalToken(id=1, token="tok", node_id=1, client_name="alice", revoked_at=None)
    resolution = portal.PortalTokenResolution(kind="client", client_row=token_row)
    raw_warning = "Не удалось применить политику доступа на узле (openvpn): bob@7 node down"
    with (
        patch(
            "app.services.unlock_codes.redeem_unlock_code",
            return_value={
                "grant_days": 7,
                "protocols_applied": ["openvpn"],
                "access_until_by_protocol": {"openvpn": None},
                "warnings": [raw_warning],
            },
        ),
        patch("app.services.access_until.effective_access_until_for_client", return_value=None),
    ):
        result = portal.redeem_public_portal_code(
            MagicMock(),
            resolution,
            code="ABCD-EFGH-IJKL",
        )

    assert len(result["warnings"]) == 1
    assert "bob" not in " ".join(result["warnings"])
    assert "node down" not in " ".join(result["warnings"])
