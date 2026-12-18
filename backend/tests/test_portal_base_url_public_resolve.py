"""Публичный резолв адреса портала не запускает подпроцессы.

``resolve_portal_base_url`` вызывается на каждом просмотре публичного портала
(страница клиента, пользовательский портал, ссылки в Telegram). Готовность
портала для ссылки проверяется только по файлам на диске: vhost и сертификат.
Живые проверки (``nginx -t``, разбор SAN сертификата через ``openssl``, поиск
IP сервера через ``hostname``/``ip``) остаются на странице настроек администратора.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services import client_portal as portal
from app.services import panel_publish_info as ppi


@pytest.fixture(autouse=True)
def _reset_caches():
    ppi.invalidate_portal_publish_status_cache()
    ppi.invalidate_server_primary_ip_cache()
    yield
    ppi.invalidate_portal_publish_status_cache()
    ppi.invalidate_server_primary_ip_cache()


def _db_with_portal_domain(host: str = "sub.example.com") -> MagicMock:
    db = MagicMock()
    row = MagicMock()
    row.value = host
    db.query.return_value.filter.return_value.first.return_value = row
    return db


def _resolve(db: MagicMock) -> str | None:
    with (
        patch("app.services.client_portal.get_settings") as gs,
        patch("app.services.env_file.EnvFileService") as env_cls,
        patch("app.services.panel_publish_info.resolve_panel_publish_mode", return_value="reverse_proxy"),
        patch("app.services.panel_publish_info.resolve_active_publish_mode_key", return_value="nginx_le"),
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
            "HTTPS_PUBLIC_PORT": "443",
            "PUBLISH_MODE": "nginx_le",
        }.get(key, default)
        return portal.resolve_portal_base_url(db)


def test_public_resolve_makes_no_subprocess_calls(monkeypatch, tmp_path):
    cert = tmp_path / "portal.pem"
    cert.write_text("cert", encoding="utf-8")
    calls: list[list[str]] = []

    def fail_run(args, **kwargs):
        calls.append(list(args))
        raise AssertionError(f"subprocess on the public portal path: {args}")

    monkeypatch.setattr(
        ppi, "subprocess", SimpleNamespace(run=fail_run, TimeoutExpired=subprocess.TimeoutExpired)
    )
    monkeypatch.setattr(ppi, "is_nginx_installed", lambda: True)
    monkeypatch.setattr(ppi, "nginx_has_vhost_for_domain", lambda domain: True)
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: str(cert))
    monkeypatch.setattr(
        ppi,
        "cert_covers_hostname",
        lambda *args, **kwargs: pytest.fail("openssl SAN check on the public portal path"),
    )

    assert _resolve(_db_with_portal_domain()) == "https://sub.example.com"
    assert calls == []


def test_public_resolve_keeps_requiring_vhost_and_cert(monkeypatch, tmp_path):
    cert = tmp_path / "portal.pem"
    cert.write_text("cert", encoding="utf-8")
    monkeypatch.setattr(
        ppi,
        "subprocess",
        SimpleNamespace(run=lambda *a, **k: pytest.fail("subprocess"), TimeoutExpired=subprocess.TimeoutExpired),
    )
    monkeypatch.setattr(ppi, "is_nginx_installed", lambda: True)

    monkeypatch.setattr(ppi, "nginx_has_vhost_for_domain", lambda domain: False)
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: str(cert))
    assert _resolve(_db_with_portal_domain()) is None

    ppi.invalidate_portal_publish_status_cache()
    monkeypatch.setattr(ppi, "nginx_has_vhost_for_domain", lambda domain: True)
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: str(tmp_path / "missing.pem"))
    assert _resolve(_db_with_portal_domain()) is None

    ppi.invalidate_portal_publish_status_cache()
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: str(cert))
    assert _resolve(_db_with_portal_domain()) == "https://sub.example.com"


def test_admin_status_keeps_the_live_nginx_check(monkeypatch, tmp_path):
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    cert = tmp_path / "portal.pem"
    cert.write_text("cert", encoding="utf-8")
    monkeypatch.setattr(
        ppi, "subprocess", SimpleNamespace(run=fake_run, TimeoutExpired=subprocess.TimeoutExpired)
    )
    monkeypatch.setattr(ppi, "is_nginx_installed", lambda: True)
    monkeypatch.setattr(ppi, "nginx_has_vhost_for_domain", lambda domain: True)
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: str(cert))
    monkeypatch.setattr(ppi, "cert_covers_hostname", lambda cert_path, host: True)

    status = ppi.build_portal_publish_status(
        portal_domain="sub.example.com",
        panel_domain="panel.example.com",
        publish_mode="nginx_le",
    )

    assert status["portal_ready"] is True
    assert ["nginx", "-t"] in calls
