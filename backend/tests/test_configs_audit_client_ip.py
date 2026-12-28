"""SEC-CROS-01: config audit entries take the real client IP behind a trusted proxy."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.routers import configs as configs_router


def test_config_sync_logs_resolved_client_ip(monkeypatch):
    import app.config as config_module

    calls: list[dict] = []
    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: SimpleNamespace(trusted_proxy_ip_list=["127.0.0.1"]),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        id=1, username="admin"
    )
    admin = SimpleNamespace(id=1, username="admin")
    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda _db: None)
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(
        configs_router,
        "import_clients_from_disk",
        lambda _db, _node, _owner, **_kwargs: SimpleNamespace(imported=1, removed=0),
    )
    monkeypatch.setattr(configs_router, "format_config_disk_sync_message", lambda _result: "ok")
    monkeypatch.setattr(configs_router, "log_action", lambda _db, **kwargs: calls.append(kwargs))
    request = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.7, 203.0.113.5"},
    )

    configs_router.sync_from_antizapret(db=db, admin=admin, request=request)

    assert calls[0]["remote_addr"] == "203.0.113.5"
