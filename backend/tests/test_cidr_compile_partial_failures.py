"""Compile-stage write failures must be reported, not silently swallowed.

``result["failed"]`` used to stay empty, so the UI always showed "ошибок: 0"
and the only visible outcome of a failed file write was a vague "Нет данных в
БД для обновления" message.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.cidr import list_files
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
    real_replace = list_files.os.replace

    def failing_replace(source, target):
        if Path(target).name == SECOND:
            raise OSError("No space left on device")
        real_replace(source, target)

    (list_dir / SECOND).write_text("9.9.9.0/24\n", encoding="utf-8")
    monkeypatch.setattr(list_files.os, "replace", failing_replace)

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=_session(),
        cidr_db=_session(),
        selected_files=[FIRST, SECOND],
    )

    assert result["failed"] == [{"file": SECOND, "error": "No space left on device"}]
    assert [item["file"] for item in result["updated"]] == [FIRST]
    assert result["success"] is True
    assert result["quality_report"]["providers"][SECOND]["status"] == "failed"
    assert (list_dir / FIRST).exists()
    # The previous list stays whole and no temp file is left next to it.
    assert (list_dir / SECOND).read_text(encoding="utf-8") == "9.9.9.0/24\n"
    assert {path.name for path in list_dir.iterdir()} == {FIRST, SECOND}


def test_all_writes_failing_says_nothing_updated(list_dir, monkeypatch):
    def failing_mkstemp(**_kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(list_files.tempfile, "mkstemp", failing_mkstemp)

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=_session(),
        cidr_db=_session(),
        selected_files=[FIRST, SECOND],
    )

    assert result["success"] is False
    assert result["updated"] == []
    assert len(result["failed"]) == 2
