"""HA verify keeps certificate findings in the API payload (FE-26, frontend-17-F1).

`NodeSyncVerifyResponse(**result)` silently dropped `openvpn_profile_certs` and
`NodeSyncMismatch.issues`, so the panel showed "Готово" while a replica served
expired certificates.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import BackgroundTask, NodeSyncGroup, User, UserRole
from app.routers import logs
from app.routers import node_sync as node_sync_router

ISSUE = {
    "client_name": "ivan",
    "path": "/root/antizapret/client/ivan.ovpn",
    "filename": "ivan.ovpn",
    "serial_hex": "0A1B",
    "status": "cert_expired",
}

VERIFY_RESULT = {
    "ready": False,
    "shared_domain": "vpn.example.com",
    "shared_domain_wireguard": "vpn.example.com",
    "primary_node_id": 1,
    "replicas": [
        {
            "node_id": 2,
            "node_name": "replica",
            "online": True,
            "mismatches": [{"kind": "openvpn_profile_certs", "issues": [ISSUE]}],
        }
    ],
    "summary": "Расхождения между основным узлом и репликой",
    "openvpn_profile_certs": {
        "ready": False,
        "primary_issues": [],
        "replica_issues": {"2": [ISSUE]},
    },
    "file_detail_unavailable": [
        {
            "node_id": 2,
            "node_name": "replica",
            "detail": "Детализация по файлам недоступна на реплике — обновите node agent и повторите проверку.",
        }
    ],
}


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _group(db) -> NodeSyncGroup:
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        shared_domain_wireguard="vpn.example.com",
        primary_node_id=1,
        replica_node_ids="[2]",
        sync_mode="manual_full",
        sync_status="unknown",
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def test_verify_endpoint_returns_certificate_issues(db, monkeypatch):
    group = _group(db)
    monkeypatch.setattr(node_sync_router, "verify_sync_group", lambda _db, _group: dict(VERIFY_RESULT))

    response = node_sync_router.verify_sync_group_endpoint(group.id, None, db=db)

    assert response.ready is False
    assert response.openvpn_profile_certs is not None
    assert response.openvpn_profile_certs.ready is False
    assert response.openvpn_profile_certs.replica_issues["2"][0].client_name == "ivan"
    mismatch = response.replicas[0].mismatches[0]
    assert mismatch.kind == "openvpn_profile_certs"
    assert mismatch.issues[0].status == "cert_expired"
    assert mismatch.issues[0].serial_hex == "0A1B"


def test_verify_endpoint_keeps_file_detail_capability_note(db, monkeypatch):
    group = _group(db)
    monkeypatch.setattr(node_sync_router, "verify_sync_group", lambda _db, _group: dict(VERIFY_RESULT))

    response = node_sync_router.verify_sync_group_endpoint(group.id, None, db=db)

    assert response.file_detail_unavailable[0].node_id == 2
    assert response.file_detail_unavailable[0].detail


def test_group_list_keeps_stored_verify_payload(db):
    group = _group(db)
    group.last_verify_result = json.dumps(VERIFY_RESULT, ensure_ascii=False)
    db.commit()

    response = node_sync_router._to_response(group, db)

    assert response.last_verify_result is not None
    assert response.last_verify_result.openvpn_profile_certs.replica_issues["2"][0].filename == "ivan.ovpn"
    assert response.last_verify_result.replicas[0].mismatches[0].issues[0].client_name == "ivan"


def test_verify_payload_keeps_auto_heal_counter(db, monkeypatch):
    group = _group(db)
    result = dict(VERIFY_RESULT)
    result["auto_heal_failures"] = 2
    monkeypatch.setattr(node_sync_router, "verify_sync_group", lambda _db, _group: result)

    response = node_sync_router.verify_sync_group_endpoint(group.id, None, db=db)

    assert response.auto_heal_failures == 2


def test_legacy_verify_payload_does_not_break_group_list(db):
    group = _group(db)
    group.last_verify_result = json.dumps({"ready": False, "summary": "старый формат"})
    db.commit()

    response = node_sync_router._to_response(group, db)

    assert response.last_verify_result is None


@pytest.mark.parametrize(
    ("ready", "expected"),
    [(False, "error"), (True, "ok"), (None, "unknown")],
)
def test_history_preserves_failed_verify_and_resolves_only_the_matching_retry(db, monkeypatch, ready, expected):
    from app.services import background_tasks

    group = _group(db)
    admin = User(username="test-admin", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    monkeypatch.setattr(node_sync_router.settings, "audit_log_enabled", True)
    results = iter([VERIFY_RESULT, dict(VERIFY_RESULT, ready=True, replicas=[], openvpn_profile_certs=None)])
    monkeypatch.setattr(node_sync_router, "verify_sync_group", lambda *_: next(results))
    node_sync_router.verify_sync_group_endpoint(group.id, admin, db)
    task = BackgroundTask(id="a" * 32, task_type="node_sync_retry_settings", status="running")
    db.add(task)
    db.commit()
    service = node_sync_router.background_task_service
    monkeypatch.setattr(service, "find_active_task", lambda *a, **k: None)
    monkeypatch.setattr(service, "enqueue_background_task", lambda *a, **k: task)
    node_sync_router.retry_replica_settings_endpoint(group.id, admin, db)

    def outcomes():
        return logs.action_logs(limit=100, db=db, _=admin)

    assert [row["outcome"] for row in outcomes()] == ["pending", "error"]
    monkeypatch.setattr(background_tasks, "SessionLocal", sessionmaker(bind=db.get_bind()))
    service.run_background_task(
        task.id,
        lambda: {"success": True, "output": json.dumps({"verify_ready": ready, "error": "secret-output"})},
    )
    db.expire_all()
    assert task.status == "completed"
    assert [row["outcome"] for row in outcomes()] == [expected, "error"]
    assert "secret-output" not in str(outcomes())

    # Older tasks stored the verification result without the pipeline envelope.
    task.status = "completed"
    task.output = json.dumps({"verify_ready": False, "error": "secret-output"})
    db.commit()
    node_sync_router.verify_sync_group_endpoint(group.id, admin, db)
    rows = outcomes()
    assert [row["outcome"] for row in rows] == ["ok", "error", "error"]
    assert all(row["username"] == admin.username for row in rows)
    assert task.id in rows[1]["details"]
    assert "secret-output" not in str(rows) and ISSUE["filename"] not in str(rows)
    db.delete(task)
    db.commit()
    assert outcomes()[1]["outcome"] == "unknown"
