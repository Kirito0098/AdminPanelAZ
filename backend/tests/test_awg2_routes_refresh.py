from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.services import awg2
from app.services import awg2_routes


PROFILE = """\
[Interface]
PrivateKey = uF1zPrivateKeyStays=
Address = 10.29.8.55/32
DNS = 172.29.8.1
Jc = 3
Jmin = 50
H1 = 1234567

[Peer]
PublicKey = serverPubKeyStays=
Endpoint = vpnclaymore.ru:24258
AllowedIPs = 198.18.0.0/15, 10.0.0.0/8
PersistentKeepalive = 25
"""


def _layout(tmp_path: Path) -> Path:
    overlay = tmp_path / "overlay"
    tunnel_dir = overlay / "clients" / "antizapret"
    tunnel_dir.mkdir(parents=True)
    (tunnel_dir / "antizapret-Alice-am.conf").write_text(PROFILE, encoding="utf-8")
    (overlay / "services.env").write_text("AZ_SUBNET=172.29.9\nAZ_DNS=172.29.8.1\n", encoding="utf-8")
    (tmp_path / "ips").write_text("1.2.3.0/24, 4.5.6.7/32\n", encoding="utf-8")
    return overlay


@contextmanager
def _env(tmp_path: Path, overlay: Path):
    with (
        patch.object(awg2, "AWG2_CLIENT_DIR", overlay / "clients"),
        patch.object(awg2, "AWG2_SERVICES_ENV", overlay / "services.env"),
        patch.object(awg2, "AWG2_OVERLAY_DIR", overlay),
        patch.object(awg2, "AWG2_CLIENT_LOCK", tmp_path / "lock"),
        patch.object(awg2_routes, "AWG2_IPS_FILE", tmp_path / "ips"),
        patch.object(awg2_routes, "_require_installed"),
    ):
        yield


def test_dry_run_reports_diff_without_writing(tmp_path: Path):
    overlay = _layout(tmp_path)
    conf = overlay / "clients" / "antizapret" / "antizapret-Alice-am.conf"
    before = conf.read_text(encoding="utf-8")
    with _env(tmp_path, overlay), patch.object(awg2_routes, "_export_artifacts") as exporter:
        result = awg2_routes.refresh_client_routes(dry_run=True)

    assert conf.read_text(encoding="utf-8") == before
    assert not (conf.with_name(conf.name + awg2_routes.ROUTES_BACKUP_SUFFIX)).exists()
    exporter.assert_not_called()
    client = result["clients"][0]
    assert client["changed"] is True
    assert "172.29.9.0/24" in client["added"]
    assert "198.18.0.0/15" in client["removed"]
    assert result["summary"] == {"total": 1, "updated": 1, "unchanged": 0, "failed": 0, "routes": 4}
    assert result["routes"][:2] == ["172.29.9.0/24", "172.29.8.1/32"]


def test_apply_rewrites_only_allowed_ips_and_reexports(tmp_path: Path):
    overlay = _layout(tmp_path)
    conf = overlay / "clients" / "antizapret" / "antizapret-Alice-am.conf"
    with _env(tmp_path, overlay), patch.object(awg2_routes, "_export_artifacts") as exporter:
        result = awg2_routes.refresh_client_routes()

    text = conf.read_text(encoding="utf-8")
    assert "AllowedIPs = 172.29.9.0/24, 172.29.8.1/32, 1.2.3.0/24, 4.5.6.7/32\n" in text
    assert "PrivateKey = uF1zPrivateKeyStays=" in text
    assert "PublicKey = serverPubKeyStays=" in text
    assert "Address = 10.29.8.55/32" in text
    assert "Jc = 3" in text and "H1 = 1234567" in text
    assert "198.18.0.0/15" not in text
    assert (conf.with_name(conf.name + awg2_routes.ROUTES_BACKUP_SUFFIX)).read_text(encoding="utf-8") == PROFILE
    exporter.assert_called_once_with(conf, "antizapret", "Alice")
    assert result["summary"]["updated"] == 1

    with _env(tmp_path, overlay), patch.object(awg2_routes, "_export_artifacts") as exporter:
        second = awg2_routes.refresh_client_routes()
    exporter.assert_not_called()
    assert second["clients"][0]["changed"] is False
    assert second["summary"] == {"total": 1, "updated": 0, "unchanged": 1, "failed": 0, "routes": 4}


def test_only_filter_and_vpn_guard(tmp_path: Path):
    overlay = _layout(tmp_path)
    tunnel_dir = overlay / "clients" / "antizapret"
    (tunnel_dir / "antizapret-Bob-am.conf").write_text(PROFILE, encoding="utf-8")
    with _env(tmp_path, overlay), patch.object(awg2_routes, "_export_artifacts"):
        result = awg2_routes.refresh_client_routes(only=["Bob"])
        with pytest.raises(ValueError):
            awg2_routes.refresh_client_routes(tunnel="vpn")

    assert [item["name"] for item in result["clients"]] == ["Bob"]
    assert (tunnel_dir / "antizapret-Alice-am.conf").read_text(encoding="utf-8") == PROFILE
    assert "172.29.9.0/24" in (tunnel_dir / "antizapret-Bob-am.conf").read_text(encoding="utf-8")


def test_profile_without_allowed_ips_is_reported_and_untouched(tmp_path: Path):
    overlay = _layout(tmp_path)
    tunnel_dir = overlay / "clients" / "antizapret"
    broken = PROFILE.replace("AllowedIPs = 198.18.0.0/15, 10.0.0.0/8\n", "")
    (tunnel_dir / "antizapret-Broken-am.conf").write_text(broken, encoding="utf-8")
    with _env(tmp_path, overlay), patch.object(awg2_routes, "_export_artifacts"):
        result = awg2_routes.refresh_client_routes()

    assert result["summary"]["failed"] == 1
    bad = next(item for item in result["clients"] if item["name"] == "Broken")
    assert bad["error"] and "AllowedIPs" in bad["error"]
    assert (tunnel_dir / "antizapret-Broken-am.conf").read_text(encoding="utf-8") == broken


def test_missing_ips_file_raises(tmp_path: Path):
    overlay = _layout(tmp_path)
    (tmp_path / "ips").unlink()
    with _env(tmp_path, overlay), pytest.raises(ValueError):
        awg2_routes.refresh_client_routes()


def test_rewrite_keeps_crlf_and_is_idempotent():
    text = PROFILE.replace("\n", "\r\n")
    new_text, added, removed, changed = awg2_routes.rewrite_allowedips(text, ["10.0.0.0/8", "9.9.9.0/24"])
    assert changed is True
    assert "\r\nAllowedIPs = 10.0.0.0/8, 9.9.9.0/24\r\n" in new_text
    assert added == ["9.9.9.0/24"] and removed == ["198.18.0.0/15"]
    assert awg2_routes.rewrite_allowedips(new_text, ["10.0.0.0/8", "9.9.9.0/24"])[3] is False


def test_remote_adapter_refreshes_routes_via_agent(monkeypatch):
    from app.services.node_adapter import RemoteNodeAdapter

    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    captured: dict = {}

    def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)
        return {"dry_run": True, "routes": [], "clients": [], "summary": {}}

    monkeypatch.setattr(adapter, "_request", fake_request)

    result = adapter.awg2_refresh_client_routes(dry_run=True)

    assert captured["method"] == "POST"
    assert captured["path"] == "/awg2/clients/routes/refresh"
    assert captured["json"] == {"dry_run": True}
    assert result["dry_run"] is True


@pytest.mark.parametrize("status_code", [404, 405])
def test_remote_adapter_maps_missing_routes_endpoint_to_update_hint(monkeypatch, status_code):
    from app.services.node_adapter import RemoteNodeAdapter

    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)

    def missing(*_args, **_kwargs):
        raise HTTPException(
            status_code=status_code,
            detail={"code": "node_error", "message": "Not Found", "hint": ""},
        )

    monkeypatch.setattr(adapter, "_request", missing)

    with pytest.raises(HTTPException) as exc:
        adapter.awg2_refresh_client_routes(dry_run=True)

    assert exc.value.status_code == 503
    assert "Обновите node agent панели на узле" in str(exc.value.detail)
    assert "1.18.2" in str(exc.value.detail)


def test_remote_adapter_maps_non_json_routes_response_to_update_hint(monkeypatch):
    from app.services.node_adapter import RemoteNodeAdapter

    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)

    def not_json(*_args, **_kwargs):
        raise json.JSONDecodeError("Expecting value", "<html>404</html>", 0)

    monkeypatch.setattr(adapter, "_request", not_json)

    with pytest.raises(HTTPException) as exc:
        adapter.awg2_refresh_client_routes(dry_run=True)

    assert exc.value.status_code == 503
    assert "Обновите node agent панели на узле" in str(exc.value.detail)
    assert "1.18.2" in str(exc.value.detail)


def test_remote_adapter_maps_unexpected_routes_json_to_update_hint(monkeypatch):
    from app.services.node_adapter import RemoteNodeAdapter

    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    monkeypatch.setattr(adapter, "_request", lambda *_args, **_kwargs: ["unexpected"])

    with pytest.raises(HTTPException) as exc:
        adapter.awg2_refresh_client_routes(dry_run=True)

    assert exc.value.status_code == 503
    assert "Обновите node agent панели на узле" in str(exc.value.detail)
