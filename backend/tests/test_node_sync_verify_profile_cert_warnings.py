"""HA-7: проблемы сертификатов в .ovpn — предупреждение, а не неготовность группы.

Сертификат внутри профиля (отозван/истёк) не делает узел неспособным принять DNS-трафик:
``ready`` остаётся True, авто-лечение по такому расхождению не запускается, счётчик
``auto_heal_failures`` не растёт. Verify отдаёт предупреждение с числом затронутых клиентов
в ``summary`` и в ``openvpn_profile_certs``.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from app.services.node_sync import client_sync, reconcile_worker, verify
from app.services.openvpn_pki import ProfileCertIssue, ProfileValidationResult


@pytest.fixture(autouse=True)
def _no_replica_sync_in_progress(monkeypatch):
    """Reconcile looks for running tasks through the global SessionLocal, i.e. in the panel's real database."""
    monkeypatch.setattr(client_sync.background_task_service, "find_active_task", lambda *_a, **_k: None)


ISSUE = ProfileCertIssue(
    client_name="bob",
    path="/root/antizapret/client/bob.ovpn",
    filename="bob.ovpn",
    serial_hex="0A1B",
    status="expired",
)
ANOTHER_ISSUE = ProfileCertIssue(
    client_name="ed",
    path="/root/antizapret/client/ed.ovpn",
    filename="ed.ovpn",
    serial_hex="0C1D",
    status="revoked",
)


class _NodeAdapter:
    def __init__(self) -> None:
        self.restart_pending = False

    def list_openvpn_clients(self) -> list[str]:
        return ["bob", "ed"]

    def list_wireguard_clients(self) -> list[str]:
        return []

    def parse_wireguard_status(self):
        return []

    def get_awg2_health(self):
        return {"installed": False}

    def get_antizapret_settings(self) -> dict[str, str]:
        return {"openvpn_host": "vpn.example.com", "wireguard_host": "vpn.example.com"}

    def get_antizapret_fingerprints(self) -> dict[str, str]:
        return {}

    def get_config_file_fingerprints(self) -> dict[str, str]:
        return {}


def _group(replica_ids: list[int] | None = None) -> MagicMock:
    group = MagicMock()
    group.id = 10
    group.primary_node_id = 1
    group.replica_node_ids = json.dumps(replica_ids or [])
    group.shared_domain = "vpn.example.com"
    group.shared_domain_wireguard = None
    group.last_verify_result = None
    return group


def _validation(issues: tuple[ProfileCertIssue, ...]) -> ProfileValidationResult:
    return ProfileValidationResult(ready=not issues, issues=issues)


def _verify(monkeypatch, *, primary_issues=(), replica_issues=None):
    primary_adapter = _NodeAdapter()
    replica_adapter = _NodeAdapter()
    replica = MagicMock()
    replica.id = 2
    replica.name = "replica"
    replica.status = "online"
    replica.openvpn_restart_pending = False
    primary = MagicMock()
    primary.id = 1
    primary.name = "primary"
    primary.status = "online"
    db = MagicMock()
    db.get.side_effect = lambda _model, node_id: primary if node_id == 1 else replica
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)

    def _adapter(node):
        return primary_adapter if node is primary else replica_adapter

    def _validate(adapter, _names=None):
        return _validation(primary_issues if adapter is primary_adapter else (replica_issues or ()))

    monkeypatch.setattr(verify, "get_adapter_for_node", _adapter)
    monkeypatch.setattr(verify, "validate_all_openvpn_profiles", _validate)
    group = _group([2]) if replica_issues is not None else _group()
    return verify.verify_sync_group(db, group)


def _mismatch_kinds(result: dict) -> list[str]:
    return [m["kind"] for replica in result["replicas"] for m in replica["mismatches"]]


def test_primary_certificate_issues_are_a_warning_not_a_mismatch(monkeypatch):
    result = _verify(monkeypatch, primary_issues=(ISSUE,))

    assert result["ready"] is True
    assert result["openvpn_profile_certs"]["ready"] is False
    assert result["openvpn_profile_certs"]["primary_issues"][0]["client_name"] == "bob"
    assert "openvpn_profile_certs" not in _mismatch_kinds(result)
    assert result["summary"]


def test_replica_certificate_issues_leave_the_replica_in_parity(monkeypatch):
    result = _verify(monkeypatch, replica_issues=(ISSUE, ANOTHER_ISSUE))

    assert result["ready"] is True
    assert result["replicas"][0]["mismatches"] == []
    assert len(result["openvpn_profile_certs"]["replica_issues"]["2"]) == 2
    assert result["summary"]


def test_certificate_mismatch_from_an_old_payload_does_not_trigger_auto_heal():
    actions, unhealable_only = reconcile_worker.classify_heal_actions(
        {
            "ready": False,
            "replicas": [
                {"mismatches": [{"kind": "openvpn_profile_certs", "issues": [{"client_name": "bob"}]}]}
            ],
        }
    )

    assert actions == set()
    assert unhealable_only is False


def test_ready_verify_with_certificate_warnings_does_not_touch_the_failure_counter(monkeypatch):
    group = _group()
    group.last_verify_result = json.dumps({"ready": False, "auto_heal_failures": 2})
    monkeypatch.setattr(
        reconcile_worker,
        "verify_sync_group",
        lambda _db, _group: {
            "ready": True,
            "summary": "ok",
            "openvpn_profile_certs": {"ready": False, "primary_issues": [], "replica_issues": {}},
        },
    )

    def _unexpected_heal(*_args, **_kwargs):
        raise AssertionError("auto-heal must not run for a ready group")

    monkeypatch.setattr(reconcile_worker, "_attempt_incremental_heal", _unexpected_heal)

    drift_item, stop_tick = reconcile_worker._reconcile_group(MagicMock(), group)

    assert drift_item is None
    assert stop_tick is False
