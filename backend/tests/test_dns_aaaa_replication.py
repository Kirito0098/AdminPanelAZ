"""PUT /dns-aaaa возвращает предупреждения, если HA-реплики не получили файл."""

from __future__ import annotations

from types import SimpleNamespace

from app.routers import dns_aaaa as dns_aaaa_router
from app.schemas import DnsAaaaUpdate


class _Adapter:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def read_config_file(self, name: str) -> str:
        return self.files.get(name, "mode: server\n")

    def write_config_file(self, name: str, content: str) -> None:
        self.files[name] = content


def _patch_noop(monkeypatch, adapter, replication_result):
    monkeypatch.setattr(dns_aaaa_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        dns_aaaa_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="primary", host="10.0.0.1"),
    )
    monkeypatch.setattr(dns_aaaa_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(dns_aaaa_router, "log_action", lambda *_a, **_k: None)
    captured: dict = {}

    def _replicate(db, **kwargs):
        captured.update(kwargs)
        return replication_result

    monkeypatch.setattr(dns_aaaa_router, "maybe_replicate_config_files", _replicate)
    return captured


def test_set_dns_aaaa_reports_replica_replication_errors(monkeypatch):
    adapter = _Adapter()
    captured = _patch_noop(
        monkeypatch,
        adapter,
        {
            "skipped": False,
            "success": False,
            "replicated": [],
            "errors": [{"node_name": "replica", "error": "node offline"}],
        },
    )
    admin = SimpleNamespace(id=1, username="admin")

    result = dns_aaaa_router.set_dns_aaaa(
        payload=DnsAaaaUpdate(target="antizapret", nodata=True),
        db=SimpleNamespace(),
        current_user=admin,
    )

    assert result.antizapret == "nodata"
    assert len(result.warnings) == 1
    assert "node offline" in result.warnings[0]
    assert captured["file_keys"] == ["kresd_custom"]
    assert captured["content_overrides"]["kresd_custom"] == adapter.files["custom.lua"]


def test_set_dns_aaaa_success_has_no_warnings(monkeypatch):
    adapter = _Adapter()
    _patch_noop(
        monkeypatch,
        adapter,
        {"skipped": False, "success": True, "replicated": [{"node_id": 2}], "errors": []},
    )

    result = dns_aaaa_router.set_dns_aaaa(
        payload=DnsAaaaUpdate(target="antizapret", nodata=True),
        db=SimpleNamespace(),
        current_user=SimpleNamespace(id=1, username="admin"),
    )

    assert result.antizapret == "nodata"
    assert result.warnings == []


def test_get_dns_aaaa_has_no_warnings(monkeypatch):
    adapter = _Adapter()
    monkeypatch.setattr(dns_aaaa_router, "get_active_adapter", lambda _db: adapter)

    result = dns_aaaa_router.get_dns_aaaa(db=SimpleNamespace(), _=SimpleNamespace(id=1))

    assert result.warnings == []
