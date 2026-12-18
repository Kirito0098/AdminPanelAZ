"""A kresd apply failure must fail the transfer loudly, not "update the node agent".

``PUT /configs/files/custom2.lua`` answers 400 «kresd@2 не запустился …, прежний файл
восстановлен» and the panel used to map every 400 for an agent-gated file to
``ConfigFileUnsupportedError``: HA heal then reported the file as unsupported/skipped and the
group stayed quiet about a config that was never applied.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.services import edit_files_transfer
from app.services.file_editor import ConfigFileUnsupportedError

KRESD_DETAIL = (
    "kresd@2 не запустился с новым custom2.lua, прежний файл восстановлен. "
    "Ошибка: Job for kresd@2.service failed because the control process exited with error code"
)


class _Source:
    def read_config_file(self, filename: str) -> str:
        return "policy.add(policy.all(policy.STUB))\n"


class _Target:
    def __init__(self, error: Exception):
        self.error = error
        self.written: list[tuple[str, str]] = []

    def write_config_file(self, filename: str, content: str) -> None:
        if self.error is not None:
            raise self.error
        self.written.append((filename, content))


def _wire(monkeypatch, target: _Target) -> None:
    source = MagicMock()
    source.id = 1
    source.name = "primary"
    replica = MagicMock()
    replica.id = 2
    replica.name = "replica"
    monkeypatch.setattr(edit_files_transfer, "get_active_node", lambda _db: source)
    monkeypatch.setattr(
        edit_files_transfer,
        "get_adapter_for_node",
        lambda node: _Source() if node is source else target,
    )
    monkeypatch.setattr(edit_files_transfer, "resolve_deploy_targets", lambda _db, **_kw: ([replica], []))
    monkeypatch.setattr(edit_files_transfer, "is_vpn_node", lambda _node: True)


def _run(db, *, skip_unsupported: bool):
    return edit_files_transfer.run_edit_files_transfer(
        db,
        file_keys=["kresd_custom2"],
        target_node_ids=[2],
        skip_unsupported=skip_unsupported,
    )


@pytest.mark.parametrize("skip_unsupported", [True, False])
def test_kresd_apply_failure_fails_the_node_with_the_agent_text(monkeypatch, skip_unsupported):
    target = _Target(
        HTTPException(
            status_code=502,
            detail={"code": "node_error", "message": KRESD_DETAIL, "hint": "Смотрите сообщение агента"},
        )
    )
    _wire(monkeypatch, target)

    result = _run(MagicMock(), skip_unsupported=skip_unsupported)

    assert result["success"] is False
    assert result["nodes_failed"] == 1
    node = result["per_node"][0]
    assert node["status"] == "failed"
    assert node.get("unsupported_files", []) == []
    assert node["error"] == KRESD_DETAIL
    assert node["failed"][0]["error"] == KRESD_DETAIL


def test_agent_gated_400_is_still_reported_as_unsupported(monkeypatch):
    target = _Target(ConfigFileUnsupportedError("custom2.lua"))
    _wire(monkeypatch, target)

    skipped = _run(MagicMock(), skip_unsupported=True)
    loud = _run(MagicMock(), skip_unsupported=False)

    assert skipped["success"] is True
    assert skipped["per_node"][0]["unsupported_files"] == ["custom2.lua"]
    assert loud["success"] is False
    loud_node = loud["per_node"][0]
    assert loud_node["status"] == "failed"
    assert [item["file"] for item in loud_node["failed"]] == ["custom2.lua"]
    assert loud_node["error"]
