from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import panel_publish_info as ppi


@pytest.fixture(autouse=True)
def _reset_cache():
    ppi.invalidate_portal_publish_status_cache()
    ppi.invalidate_server_primary_ip_cache()
    yield
    ppi.invalidate_portal_publish_status_cache()
    ppi.invalidate_server_primary_ip_cache()


def test_portal_status_uses_single_nginx_probe(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ppi, "subprocess", SimpleNamespace(run=fake_run))
    monkeypatch.setattr(ppi, "is_nginx_installed", lambda: True)
    monkeypatch.setattr(ppi, "nginx_has_vhost_for_domain", lambda domain: True)
    monkeypatch.setattr(ppi, "nginx_ssl_cert_path_for_domain", lambda domain: "")
    monkeypatch.setattr(ppi, "cert_covers_hostname", lambda cert, host: False)

    first = ppi.build_portal_publish_status(
        portal_domain="sub.example.com",
        panel_domain="panel.example.com",
        publish_mode="nginx_le",
    )
    assert calls
    first_call_count = len(calls)

    second = ppi.build_portal_publish_status(
        portal_domain="sub.example.com",
        panel_domain="panel.example.com",
        publish_mode="nginx_le",
    )
    assert second == first
    assert len(calls) == first_call_count

    ppi.build_portal_publish_status(
        portal_domain="other.example.com",
        panel_domain="panel.example.com",
        publish_mode="nginx_le",
    )
    assert len(calls) > first_call_count
