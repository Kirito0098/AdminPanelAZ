"""Compile-stage write failures must be reported, not silently swallowed.

``result["failed"]`` used to stay empty, so the UI always showed "ошибок: 0"
and the only visible outcome of a failed file write was a vague "Нет данных в
БД для обновления" message.
"""

from types import SimpleNamespace

import pytest

from app.services.cidr.pipeline import db_pipeline

FIRST = "amazon-ips.txt"
SECOND = "cloudflare-ips.txt"


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def with_entities(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, meta_rows, cidr_rows):
        self._meta_rows = meta_rows
        self._cidr_rows = cidr_rows

    def query(self, model):
        if model.__name__ == "ProviderMeta":
            return _FakeQuery(self._meta_rows)
        return _FakeQuery(self._cidr_rows)


@pytest.fixture
def list_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(db_pipeline.constants, "LIST_DIR", str(tmp_path))
    monkeypatch.setattr(db_pipeline, "_make_runtime_backup", lambda files: ("", []))
    monkeypatch.setattr(db_pipeline, "_get_openvpn_route_total_cidr_limit", lambda: 100000)
    return tmp_path


def _session():
    providers = {
        FIRST: ["1.1.1.0/24"],
        SECOND: ["2.2.2.0/24"],
    }
    meta_rows = [
        SimpleNamespace(
            provider_key=name,
            refresh_status="ok",
            cidr_count=len(cidrs),
            source_used="test",
        )
        for name, cidrs in providers.items()
    ]
    cidr_rows = [
        SimpleNamespace(provider_key=name, cidr=cidr, region_scope=None, country_codes=None)
        for name, cidrs in providers.items()
        for cidr in cidrs
    ]
    return _FakeSession(meta_rows, cidr_rows)


def test_write_error_is_reported_in_failed(list_dir, monkeypatch):
    real_open = open
    target = list_dir / SECOND

    def failing_open(path, *args, **kwargs):
        if str(path) == str(target):
            raise OSError("No space left on device")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(db_pipeline, "open", failing_open, raising=False)

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=_session(),
        cidr_db=_session(),
        selected_files=[FIRST, SECOND],
    )

    assert result["failed"] == [{"file": SECOND, "error": "No space left on device"}]
    assert [item["file"] for item in result["updated"]] == [FIRST]
    assert result["success"] is True
    assert "ошиб" in result["message"]
    assert result["quality_report"]["providers"][SECOND]["status"] == "failed"
    assert (list_dir / FIRST).exists()
    assert not (list_dir / SECOND).exists()


def test_all_writes_failing_says_nothing_updated(list_dir, monkeypatch):
    def failing_open(path, *args, **kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(db_pipeline, "open", failing_open, raising=False)

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=_session(),
        cidr_db=_session(),
        selected_files=[FIRST, SECOND],
    )

    assert result["success"] is False
    assert len(result["failed"]) == 2
    assert result["message"] == "Не удалось обновить CIDR-файлы из БД"
