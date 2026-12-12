"""Статус CIDR для Mini App не должен дважды сканировать артефакты сборки."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.services import tg_mini_status


class _FakeDbUpdater:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def get_db_status(self) -> dict:
        return {
            "providers": {"custom": {"cidr_count": 10}},
            "alerts": [],
            "last_refresh_status": "ok",
        }


@pytest.fixture()
def payload_env(monkeypatch):
    monkeypatch.setattr(tg_mini_status, "find_any_active_pipeline_task", lambda: None)
    monkeypatch.setattr(tg_mini_status, "summarize_last_deploy", lambda: {"pushed_count": 1})
    monkeypatch.setattr("app.cidr_database.CidrSessionLocal", lambda: MagicMock())
    monkeypatch.setattr(
        "app.services.cidr.pipeline.db_service.CidrDbUpdaterService", _FakeDbUpdater
    )

    def setup(artifacts: list[Path]) -> list[int]:
        calls: list[int] = []

        def fake_list() -> list[Path]:
            calls.append(1)
            return list(artifacts)

        monkeypatch.setattr(tg_mini_status, "list_compile_artifacts", fake_list)
        return calls

    return setup


def test_cidr_status_scans_compile_artifacts_once(payload_env, monkeypatch):
    calls = payload_env([Path("/tmp/custom-ips.txt")])
    monkeypatch.setattr(tg_mini_status, "summarize_last_compile", lambda: {"files_updated": 1})

    payload = tg_mini_status.build_cidr_status_payload(MagicMock())

    assert len(calls) == 1
    assert payload["has_compile_artifacts"] is True
    assert payload["last_compile"] == {"files_updated": 1}


def test_cidr_status_without_artifacts_skips_the_compile_summary(payload_env, monkeypatch):
    calls = payload_env([])
    summarize = MagicMock()
    monkeypatch.setattr(tg_mini_status, "summarize_last_compile", summarize)

    payload = tg_mini_status.build_cidr_status_payload(MagicMock())

    assert len(calls) == 1
    assert payload["has_compile_artifacts"] is False
    assert payload["last_compile"] is None
    summarize.assert_not_called()
