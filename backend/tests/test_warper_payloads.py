"""Нестандартный ответ warper_api не валит /warper/updates/check и /warper/domains."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.routers import warper as warper_router


def _db_with_adapter(monkeypatch, adapter):
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(
        warper_router, "get_active_node", lambda db: SimpleNamespace(id=1, name="n", host="h")
    )
    return MagicMock()


def test_updates_check_survives_non_dict_agent_payload(monkeypatch):
    adapter = SimpleNamespace(warper_check_for_updates=lambda force=False: ["v1", "v2"])
    db = _db_with_adapter(monkeypatch, adapter)

    response = warper_router.warper_updates_check(force=False, _=None, db=db)

    assert response.update_available is False
    assert response.model_extra["raw"] == ["v1", "v2"]


def test_updates_check_keeps_extra_keys(monkeypatch):
    adapter = SimpleNamespace(
        warper_check_for_updates=lambda force=False: {
            "current": "1.0",
            "remote": "1.1",
            "update_available": True,
            "branch": "main",
        }
    )
    db = _db_with_adapter(monkeypatch, adapter)

    response = warper_router.warper_updates_check(force=True, _=None, db=db)

    assert response.update_available is True
    assert response.model_extra["branch"] == "main"


def test_domains_survives_a_new_list_from_the_agent(monkeypatch):
    adapter = SimpleNamespace(
        get_warper_domains_bundle=lambda: {
            "domains": [],
            "lists": {"gemini": True, "chatgpt": True, "youtube": True},
            "user_text": "",
        }
    )
    db = _db_with_adapter(monkeypatch, adapter)

    response = warper_router.warper_domains_list(_=None, db=db)

    assert response.lists.gemini is True
    assert response.lists.model_extra["youtube"] is True


def test_domains_survives_non_dict_bundle(monkeypatch):
    adapter = SimpleNamespace(get_warper_domains_bundle=lambda: "broken")
    db = _db_with_adapter(monkeypatch, adapter)

    response = warper_router.warper_domains_list(_=None, db=db)

    assert response.domains == []
    assert response.lists.gemini is False
