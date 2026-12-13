"""GET /openvpn-tuning только читает; восстановление выбора панели — явное действие."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.routers import openvpn_tuning as tuning_router


def _node():
    return SimpleNamespace(id=1, openvpn_duplicate_cn=True, openvpn_detailed_logs=False)


def test_get_reports_drift_without_rewriting_the_config(monkeypatch):
    adapter = SimpleNamespace(
        get_openvpn_tuning=lambda: {
            "duplicate_cn": "off",
            "logs": "off",
            "warnings": [],
        },
        apply_openvpn_tuning=MagicMock(side_effect=AssertionError("GET must not apply tuning")),
    )
    monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(tuning_router, "get_active_node", lambda db: _node())

    result = tuning_router.get_openvpn_tuning(db=MagicMock(), _=SimpleNamespace(id=1))

    adapter.apply_openvpn_tuning.assert_not_called()
    assert result.in_sync is False
    assert result.restore_needed is True
    assert any("Вернуть выбор панели" in warning for warning in result.warnings)


def test_get_in_sync_needs_no_restore(monkeypatch):
    adapter = SimpleNamespace(
        get_openvpn_tuning=lambda: {
            "duplicate_cn": "on",
            "logs": "off",
            "warnings": [],
        }
    )
    monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(tuning_router, "get_active_node", lambda db: _node())

    result = tuning_router.get_openvpn_tuning(db=MagicMock(), _=SimpleNamespace(id=1))

    assert result.in_sync is True
    assert result.restore_needed is False
    assert result.warnings == []
