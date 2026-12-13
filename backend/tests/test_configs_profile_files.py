"""/configs/profile-files не глушит ошибку узла и не веером спрашивает профили по одному."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.models import VpnType
from app.routers.configs import PROFILE_FILES_FALLBACK_BUDGET_S, _fetch_profile_files_map


def _config(config_id: int, name: str):
    return SimpleNamespace(
        id=config_id,
        client_name=name,
        vpn_type=VpnType.openvpn,
        sync_group_id=None,
        owner_id=None,
    )


def _files(name: str) -> list[dict[str, str]]:
    return [{"name": f"{name}.ovpn", "size": 1, "modified": ""}]


def test_node_link_error_is_propagated_without_per_client_retry():
    adapter = MagicMock()
    adapter.get_profile_files_batch.side_effect = HTTPException(
        status_code=504, detail={"code": "node_timeout", "message": "таймаут", "hint": "h"}
    )
    configs = [_config(1, "ivan"), _config(2, "petr")]

    with pytest.raises(HTTPException) as exc_info:
        _fetch_profile_files_map(adapter, configs)

    assert exc_info.value.status_code == 504
    assert exc_info.value.detail["code"] == "node_timeout"
    adapter.get_profile_files.assert_not_called()


def test_missing_batch_route_falls_back_to_per_client_calls():
    adapter = MagicMock()
    adapter.get_profile_files_batch.side_effect = HTTPException(status_code=404, detail="Not Found")
    adapter.get_profile_files.side_effect = lambda name, vpn_type: _files(name)
    configs = [_config(1, "ivan"), _config(2, "petr")]

    result = _fetch_profile_files_map(adapter, configs)

    assert [row["name"] for row in result[1]] == ["ivan.ovpn"]
    assert [row["name"] for row in result[2]] == ["petr.ovpn"]
    assert adapter.get_profile_files.call_count == 2


def test_fallback_respects_total_budget(monkeypatch):
    adapter = MagicMock()
    adapter.get_profile_files_batch.return_value = {}
    adapter.get_profile_files.side_effect = lambda name, vpn_type: _files(name)
    configs = [_config(1, "ivan"), _config(2, "petr"), _config(3, "sergey")]

    clock = iter([0.0, 0.0, PROFILE_FILES_FALLBACK_BUDGET_S + 1.0, PROFILE_FILES_FALLBACK_BUDGET_S + 2.0])
    monkeypatch.setattr("app.routers.configs.time.monotonic", lambda: next(clock))

    result = _fetch_profile_files_map(adapter, configs)

    assert result[1]
    assert adapter.get_profile_files.call_count == 1


def test_error_without_link_code_does_not_fan_out():
    adapter = MagicMock()
    adapter.get_profile_files_batch.side_effect = HTTPException(status_code=500, detail="boom")
    configs = [_config(1, "ivan")]

    result = _fetch_profile_files_map(adapter, configs)

    assert result[1] == []
    adapter.get_profile_files.assert_not_called()
