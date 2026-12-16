"""Node agent archive uploads: streamed to disk, size-capped, never fully in memory."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile


@pytest.fixture()
def agent(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)
    import node_agent.main as agent_main

    return agent_main


@pytest.fixture()
def no_full_read(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("the upload must not be read into memory as a whole")

    monkeypatch.setattr("fastapi.UploadFile.read", forbidden)


class RecordingService:
    def __init__(self):
        self.contents: list[bytes] = []
        self.paths: list[Path] = []

    def restore_antizapret_backup_for_ha_replica(self, archive_path):
        path = Path(archive_path)
        self.paths.append(path)
        self.contents.append(path.read_bytes())
        return {"archive_path": str(path), "archive_name": path.name, "detail": "ok"}

    def restore_antizapret_backup(self, archive_path):
        return self.restore_antizapret_backup_for_ha_replica(archive_path)


def _post_restore(agent, payload: bytes):
    return TestClient(agent.app).post(
        "/backups/antizapret/restore",
        files={"archive": ("backup.tar.gz", payload, "application/gzip")},
        params={"ha_replica": "true"},
        headers={"X-Node-Key": agent.NODE_AGENT_API_KEY},
    )


def test_restore_streams_upload_to_temp_file(agent, monkeypatch, no_full_read):
    service = RecordingService()
    monkeypatch.setattr(agent, "service", service)
    payload = b"archive" * (1024 * 1024 // 7 + 1)

    response = _post_restore(agent, payload)

    assert response.status_code == 200
    assert service.contents == [payload]
    assert not service.paths[0].exists()


def test_restore_rejects_oversized_archive(agent, monkeypatch):
    monkeypatch.setattr(agent, "MAX_ARCHIVE_UPLOAD_BYTES", 1024)
    service = RecordingService()
    monkeypatch.setattr(agent, "service", service)

    response = _post_restore(agent, b"x" * 4096)

    assert response.status_code == 413
    assert "МБ" in response.json()["detail"]
    assert service.paths == []


def test_profile_import_rejects_oversized_archive(agent, monkeypatch):
    monkeypatch.setattr(agent, "MAX_ARCHIVE_UPLOAD_BYTES", 1024)

    response = TestClient(agent.app).post(
        "/profiles/openvpn/import",
        files={"archive": ("profiles.tar.gz", b"x" * 4096, "application/gzip")},
        headers={"X-Node-Key": agent.NODE_AGENT_API_KEY},
    )

    assert response.status_code == 413
    assert "МБ" in response.json()["detail"]


def test_profile_import_streams_upload_to_temp_file(agent, monkeypatch, no_full_read):
    received: list[tuple[object, Path, bytes]] = []

    def fake_import(service, archive_path):
        path = Path(archive_path)
        received.append((service, path, path.read_bytes()))

    monkeypatch.setattr(agent, "service", object())
    monkeypatch.setattr(agent.archive_import_lib, "import_openvpn_profiles_from_path", fake_import)
    payload = b"profiles-archive"

    response = TestClient(agent.app).post(
        "/profiles/openvpn/import",
        files={"archive": ("profiles.tar.gz", payload, "application/gzip")},
        headers={"X-Node-Key": agent.NODE_AGENT_API_KEY},
    )

    assert response.status_code == 200
    assert received[0][2] == payload
    assert not received[0][1].exists()
