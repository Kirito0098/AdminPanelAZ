from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeSyncGroup
from app.services.backup_manager import BackupManager
from app.services.backup_nodes import resolve_restore_node
from app.services.backup_overlays import apply_backup_overlays


def test_local_mode_writes_routing_lists(tmp_path: Path):
    root = tmp_path / "az" / "config"
    payload = {
        "configs": {"include-hosts.txt": "example.com\n", "skip-me.txt": "nope"},
        "_files": {},
    }
    apply_backup_overlays(payload, mode="local", config_root=root)
    assert (root / "include-hosts.txt").read_text(encoding="utf-8") == "example.com\n"
    assert not (root / "skip-me.txt").exists()
    assert set(p.name for p in root.iterdir()) <= set(BackupManager.CONFIG_FILES)


def test_local_mode_uses_antizapret_path_env_when_config_root_omitted(tmp_path, monkeypatch):
    az_root = tmp_path / "az-root"
    monkeypatch.setenv("ANTIZAPRET_PATH", str(az_root))
    apply_backup_overlays(
        {"configs": {"include-hosts.txt": "example.com\n"}, "_files": {}},
        mode="local",
        config_root=None,
    )
    assert (az_root / "config" / "include-hosts.txt").read_text(encoding="utf-8") == "example.com\n"


def test_local_mode_imports_awg2(tmp_path, monkeypatch):
    service = MagicMock()
    service.import_narrow_backup.return_value = None
    service.apply_runtime.return_value = {"success": True}
    monkeypatch.setattr("app.services.backup_overlays.Awg2Service", lambda: service)
    apply_backup_overlays(
        {"configs": {}, "_files": {"awg2": b"overlay"}},
        mode="local",
        config_root=tmp_path / "config",
    )
    service.import_narrow_backup.assert_called_once_with(b"overlay")
    service.apply_runtime.assert_called_once()


def test_local_mode_awg2_failure_does_not_raise(tmp_path, monkeypatch):
    service = MagicMock()
    service.import_narrow_backup.side_effect = RuntimeError("boom")
    monkeypatch.setattr("app.services.backup_overlays.Awg2Service", lambda: service)
    warnings = apply_backup_overlays(
        {"configs": {"include-hosts.txt": "x\n"}, "_files": {"awg2": b"overlay"}},
        mode="local",
        config_root=tmp_path / "config",
    )
    assert (tmp_path / "config" / "include-hosts.txt").is_file()
    assert any("AWG 2.0" in warning and "boom" in warning for warning in warnings)


def test_local_mode_logs_runtime_warning_when_apply_fails(tmp_path, monkeypatch, caplog):
    service = MagicMock()
    service.import_narrow_backup.return_value = None
    service.apply_runtime.return_value = {"success": False, "errors": ["awg-quick failed"]}
    monkeypatch.setattr("app.services.backup_overlays.Awg2Service", lambda: service)
    with caplog.at_level("WARNING"):
        warnings = apply_backup_overlays(
            {"configs": {}, "_files": {"awg2": b"overlay"}},
            mode="local",
            config_root=tmp_path / "config",
        )
    assert "runtime apply after panel restore failed" in caplog.text
    assert "awg-quick failed" in caplog.text
    assert any("AWG 2.0" in warning and "awg-quick failed" in warning for warning in warnings)


def _node_adapter(monkeypatch) -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = "current"
    adapter.get_awg2_health.return_value = {"installed": True}
    adapter.export_awg2_backup.return_value = b"current-awg2"
    adapter.restore_awg2_backup.return_value = {"success": True}
    monkeypatch.setattr("app.services.backup_overlays.get_adapter_for_node", lambda _node: adapter)
    return adapter


def _apply(payload: dict, tmp_path: Path) -> list[str]:
    return apply_backup_overlays(
        payload, mode="adapter", db=MagicMock(), node=MagicMock(id=7), backup_root=tmp_path
    )


def test_adapter_mode_saves_the_current_layers_before_replacing_them(monkeypatch, tmp_path):
    adapter = _node_adapter(monkeypatch)
    payload = {"configs": {"include-hosts.txt": "x"}, "_files": {"awg2": b"ov"}}

    assert _apply(payload, tmp_path) == []

    adapter.write_config_file.assert_called_once_with("include-hosts.txt", "x")
    adapter.restore_awg2_backup.assert_called_once_with(b"ov")
    saved = Path(payload["node_copy"])
    assert (saved / "include-hosts.txt").read_text(encoding="utf-8") == "current"
    assert (saved / "az-awg2.tar.gz").read_bytes() == b"current-awg2"
    assert (saved / "az-awg2.tar.gz").stat().st_mode & 0o777 == 0o600


def test_adapter_mode_changes_nothing_when_the_current_layers_cannot_be_saved(monkeypatch, tmp_path):
    adapter = _node_adapter(monkeypatch)
    adapter.export_awg2_backup.side_effect = RuntimeError("agent 502")

    warnings = _apply({"configs": {"include-hosts.txt": "x"}, "_files": {"awg2": b"ov"}}, tmp_path)

    assert any("agent 502" in warning for warning in warnings)
    adapter.write_config_file.assert_not_called()
    adapter.restore_awg2_backup.assert_not_called()


def test_adapter_mode_returns_warnings_when_routing_lists_fail(monkeypatch, tmp_path):
    adapter = _node_adapter(monkeypatch)
    adapter.write_config_file.side_effect = RuntimeError("node offline")

    warnings = _apply({"configs": {"include-hosts.txt": "x"}, "_files": {}}, tmp_path)

    assert any("AntiZapret" in warning and "node offline" in warning for warning in warnings)


@pytest.mark.parametrize(
    ("restore_kwargs", "detail"),
    [
        ({"return_value": {"success": False, "errors": ["awg-quick failed"]}}, "awg-quick failed"),
        ({"side_effect": RuntimeError("agent 502")}, "agent 502"),
    ],
)
def test_adapter_mode_returns_warnings_when_awg2_restore_fails(monkeypatch, tmp_path, restore_kwargs, detail):
    adapter = _node_adapter(monkeypatch)
    adapter.restore_awg2_backup.configure_mock(**restore_kwargs)

    warnings = _apply({"configs": {}, "_files": {"awg2": b"ov"}}, tmp_path)

    assert any("AWG 2.0" in warning and detail in warning for warning in warnings)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            Node(id=1, name="main", host="127.0.0.1", port=9100, is_local=True),
            Node(id=2, name="berlin", host="10.0.0.2", port=9100),
            Node(id=3, name="replica", host="10.0.0.3", port=9100),
            Node(id=4, name="ru", host="10.0.0.4", port=9101, node_kind="proxy"),
            NodeSyncGroup(name="ha", shared_domain="vpn.example.com", primary_node_id=2, replica_node_ids="[3]"),
        ]
    )
    session.commit()
    yield session
    session.close()
    engine.dispose()


def _source(**kw) -> dict:
    return {"id": 2, "name": "berlin", "host": "10.0.0.2", "port": 9100, "is_local": False, **kw}


@pytest.mark.parametrize(
    ("source", "node_id", "expected"),
    [
        (_source(), None, 2),
        (_source(host="10.9.9.9"), None, 2),  # the node moved to another address
        (_source(id=9, name="old name"), None, 2),  # the same server added again
        (_source(id=1, name="x", host="127.0.0.1", is_local=True), None, 1),
        (_source(id=1, name="x", host="10.8.8.8"), None, 409),  # the id alone may belong to another server
        (_source(id=3, name="replica", host="10.0.0.3"), None, 409),
        (None, None, 409),
        (None, 1, 1),
        (_source(), 3, 400),
        (_source(), 4, 400),
    ],
)
def test_node_layers_go_back_to_the_node_they_were_taken_from(db, source, node_id, expected):
    if expected < 400:
        assert resolve_restore_node(db, source, node_id).id == expected
        return
    with pytest.raises(HTTPException) as exc:
        resolve_restore_node(db, source, node_id)
    assert exc.value.status_code == expected


def test_adapter_mode_requires_db():
    with pytest.raises(ValueError):
        apply_backup_overlays({"configs": {}, "_files": {}}, mode="adapter")
