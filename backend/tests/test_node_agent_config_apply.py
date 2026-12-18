"""A kresd restart failure must not look like an outdated node agent.

``PUT /configs/files/custom2.lua`` used to answer 400 both for a file name an old agent does
not know and for «kresd@2 не запустился, прежний файл восстановлен». The panel maps 400 on an
agent-gated name to «обновите node agent», so the apply failure was silently skipped. A file
this agent supports and still failed to apply is now 409 with the same Russian detail.
"""

from __future__ import annotations

import os

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

KRESD_DETAIL = (
    "kresd@2 не запустился с новым custom2.lua, прежний файл восстановлен. "
    "Ошибка: Job for kresd@2.service failed because the control process exited with error code"
)
UNSUPPORTED_DETAIL = "Файл недоступен для записи"


@pytest.fixture()
def agent(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)
    import node_agent.main as agent_main

    return agent_main


class _Service:
    def write_config_file(self, filename: str, content: str) -> None:
        if filename == "custom2.lua":
            raise HTTPException(status_code=400, detail=KRESD_DETAIL)
        if filename == "deny3-rpz.txt":
            raise HTTPException(status_code=400, detail=UNSUPPORTED_DETAIL)


def _put(agent, filename: str):
    return TestClient(agent.app).put(
        f"/configs/files/{filename}",
        json={"content": "$ORIGIN .\n"},
        headers={"X-Node-Key": agent.NODE_AGENT_API_KEY},
    )


def test_kresd_apply_failure_is_a_conflict_not_an_unknown_file(agent, monkeypatch):
    monkeypatch.setattr(agent, "service", _Service())

    response = _put(agent, "custom2.lua")

    assert response.status_code == 409
    assert response.json()["detail"] == KRESD_DETAIL


def test_file_name_an_older_agent_does_not_know_stays_a_bad_request(agent, monkeypatch):
    monkeypatch.setattr(agent, "service", _Service())

    response = _put(agent, "deny3-rpz.txt")

    assert response.status_code == 400
    assert response.json()["detail"] == UNSUPPORTED_DETAIL
