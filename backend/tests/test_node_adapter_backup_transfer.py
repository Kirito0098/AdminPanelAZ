"""Push full transfer: panel timeouts outlive the agent budget, archives travel as files."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app.services.antizapret_backup import (
    AntizapretBackupService,
    backup_agent_timeout_seconds,
    backup_timeout_seconds,
)
from app.services.node_adapter import RemoteNodeAdapter, node_agent_request


def _remote_adapter(monkeypatch):
    adapter = RemoteNodeAdapter(host="10.0.0.5", port=9100, api_key="k" * 32)
    calls: list[tuple[str, str, dict]] = []

    def fake_request(method: str, path: str, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/backups/antizapret":
            return {"archive_path": "/root/backup.tar.gz", "archive_name": "backup.tar.gz"}
        return {"archive_path": "/root/backup.tar.gz", "archive_name": "backup.tar.gz"}

    monkeypatch.setattr(adapter, "_request", fake_request)
    return adapter, calls


def test_create_backup_timeout_outlives_agent_budget(monkeypatch):
    adapter, calls = _remote_adapter(monkeypatch)

    adapter.create_antizapret_backup()

    timeout = calls[0][2]["timeout"]
    assert timeout > AntizapretBackupService().timeout_seconds
    assert timeout == backup_agent_timeout_seconds()


def test_replica_restore_sends_a_file_and_outlives_agent_budget(monkeypatch, tmp_path: Path):
    adapter, calls = _remote_adapter(monkeypatch)
    archive = tmp_path / "backup.tar.gz"
    archive.write_bytes(b"archive-payload")

    adapter.restore_antizapret_backup(str(archive), "backup.tar.gz", ha_replica=True)

    timeout = calls[0][2]["timeout"]
    assert timeout > backup_timeout_seconds()
    handle = calls[0][2]["files"]["archive"][1]
    assert isinstance(handle, io.BufferedReader)


def test_full_restore_budget_covers_both_agent_steps(monkeypatch, tmp_path: Path):
    adapter, calls = _remote_adapter(monkeypatch)
    archive = tmp_path / "backup.tar.gz"
    archive.write_bytes(b"archive-payload")

    adapter.restore_antizapret_backup(str(archive), "backup.tar.gz")

    assert calls[0][2]["timeout"] == backup_agent_timeout_seconds(steps=2)


def test_download_to_writes_the_streamed_body(monkeypatch, tmp_path: Path):
    adapter = RemoteNodeAdapter(host="10.0.0.5", port=9100, api_key="k" * 32)
    target = tmp_path / "archive.tar.gz"

    def fake_request(_method: str, _path: str, **kwargs):
        kwargs["stream_to"].write_bytes(b"streamed")
        return None

    monkeypatch.setattr(adapter, "_request", fake_request)

    assert adapter.download_antizapret_backup_to(target, "backup.tar.gz") == target
    assert target.read_bytes() == b"streamed"


def test_agent_request_streams_body_to_file(tmp_path: Path):
    payload = b"x" * (3 * 1024 * 1024)
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=payload)))
    target = tmp_path / "archive.tar.gz"

    result = node_agent_request(
        "GET",
        "http://10.0.0.5:9100/backups/antizapret/download",
        client=client,
        headers={"X-Node-Key": "k"},
        timeout=backup_agent_timeout_seconds(),
        mtls_enabled=False,
        stream_to=target,
    )

    assert result is None
    assert target.read_bytes() == payload


def test_agent_request_keeps_the_agent_error_for_a_streamed_download(tmp_path: Path):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(404, json={"detail": "Архив не найден"}))
    )

    with pytest.raises(HTTPException) as exc:
        node_agent_request(
            "GET",
            "http://10.0.0.5:9100/backups/antizapret/download",
            client=client,
            headers={"X-Node-Key": "k"},
            timeout=backup_agent_timeout_seconds(),
            mtls_enabled=False,
            stream_to=tmp_path / "archive.tar.gz",
        )

    assert exc.value.status_code == 404
    assert "Архив не найден" in str(exc.value.detail)
    assert not (tmp_path / "archive.tar.gz").exists()
