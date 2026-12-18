"""Inline mode must not expose config files/links outside the private chat with the bot."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.models import User, UserRole, VpnConfig, VpnType
from app.services import telegram_bot_inline_cache as cache_module
from app.services.telegram_bot_handlers import inline
from app.services.telegram_bot_handlers.inline import build_inline_results


def _ctx(user: User | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        db=MagicMock(),
        user=user,
        telegram_user_id=111,
        bot_token="token",
        mini_app_url="https://example.com/api/tg-mini",
    )


def _user() -> User:
    return User(id=1, username="ivan", password_hash="x", role=UserRole.user, telegram_id="111")


def _config() -> VpnConfig:
    return VpnConfig(id=9, node_id=1, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=1)


def _has_document_or_url(results: list[dict]) -> bool:
    for item in results:
        if item.get("type") == "document":
            return True
        if item.get("document_url"):
            return True
        content = item.get("input_message_content") or {}
        text = str(content.get("message_text") or "")
        if "/api/public/qr-download/" in text:
            return True
    return False


def test_group_chat_type_returns_private_only_article():
    results = build_inline_results(_ctx(_user()), "ivan", chat_type="group")
    assert len(results) == 1
    assert results[0]["id"] == "private_only"
    assert not _has_document_or_url(results)


def test_missing_chat_type_is_blocked():
    results = build_inline_results(_ctx(_user()), "ivan", chat_type=None)
    assert results[0]["id"] == "private_only"
    assert not _has_document_or_url(results)


def test_sender_chat_type_has_no_download_urls():
    with patch(
        "app.services.telegram_bot_handlers.inline.search_user_configs",
        return_value=[_config()],
    ):
        results = build_inline_results(_ctx(_user()), "ivan", chat_type="sender")
    assert any(r.get("type") == "article" and str(r.get("id", "")).startswith("cfg:") for r in results)
    assert not _has_document_or_url(results)


def test_supergroup_channel_and_private_blocked():
    for chat_type in ("supergroup", "channel", "private"):
        results = build_inline_results(_ctx(_user()), "", chat_type=chat_type)
        assert results[0]["id"] == "private_only", chat_type


def test_empty_result_escapes_the_query_in_the_html_message():
    with patch(
        "app.services.telegram_bot_handlers.inline.search_user_configs",
        return_value=[],
    ):
        results = build_inline_results(_ctx(_user()), "<b>чек</b> & ко", chat_type="sender")

    empty = next(result for result in results if result["id"] == "empty")
    message = empty["input_message_content"]["message_text"]
    assert "<code>&lt;b&gt;чек&lt;/b&gt; &amp; ко</code>" in message
    assert "<b>чек</b>" not in message


def _inline_ctx(user: User | None, *, telegram_user_id: str = "111") -> SimpleNamespace:
    return SimpleNamespace(
        db=MagicMock(),
        user=user,
        telegram_user_id=telegram_user_id,
        bot_token="token",
        mini_app_url="https://example.com/api/tg-mini",
    )


def test_inline_cache_does_not_leak_configs_after_telegram_unlink(monkeypatch):
    cache_module._cache.clear()
    user = _user()
    searched: list[User | None] = []

    def fake_search(_db, current_user, _query, limit):
        searched.append(current_user)
        return [_config()] if current_user is not None else []

    monkeypatch.setattr(inline, "search_user_configs", fake_search)
    monkeypatch.setattr(inline, "config_node_label", lambda _db, _cfg: "Node")
    answer = AsyncMock(return_value=True)
    monkeypatch.setattr(inline, "answer_inline_query", answer)

    asyncio.run(
        inline.handle_inline_query(
            _inline_ctx(user), {"id": "q1", "query": "ivan", "chat_type": "sender"}
        )
    )
    first = answer.await_args.args[2]
    assert any(str(item.get("id", "")).startswith("cfg:") for item in first)

    asyncio.run(
        inline.handle_inline_query(
            _inline_ctx(None), {"id": "q2", "query": "ivan", "chat_type": "sender"}
        )
    )
    second = answer.await_args.args[2]

    assert [item["id"] for item in second] == ["unlinked"]
    assert searched == [user]


def test_inline_cache_is_scoped_to_the_current_user_binding(monkeypatch):
    cache_module._cache.clear()
    user_a = User(id=1, username="ivan", password_hash="x", role=UserRole.user, telegram_id="111")
    user_b = User(id=2, username="petr", password_hash="x", role=UserRole.user, telegram_id="111")

    def fake_search(_db, current_user, _query, limit):
        config_id = 9 if current_user.id == 1 else 10
        return [VpnConfig(id=config_id, node_id=1, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=current_user.id)]

    monkeypatch.setattr(inline, "search_user_configs", fake_search)
    monkeypatch.setattr(inline, "config_node_label", lambda _db, _cfg: "Node")
    answer = AsyncMock(return_value=True)
    monkeypatch.setattr(inline, "answer_inline_query", answer)

    asyncio.run(
        inline.handle_inline_query(
            _inline_ctx(user_a), {"id": "q1", "query": "ivan", "chat_type": "sender"}
        )
    )
    asyncio.run(
        inline.handle_inline_query(
            _inline_ctx(user_b), {"id": "q2", "query": "ivan", "chat_type": "sender"}
        )
    )

    ids = [item.get("id") for item in answer.await_args.args[2]]
    assert "cfg:10" in ids
    assert "cfg:9" not in ids


def test_unlinked_inline_results_are_not_cached(monkeypatch):
    cache_module._cache.clear()
    answer = AsyncMock(return_value=True)
    monkeypatch.setattr(inline, "answer_inline_query", answer)

    asyncio.run(
        inline.handle_inline_query(
            _inline_ctx(None), {"id": "q1", "query": "ivan", "chat_type": "sender"}
        )
    )

    assert cache_module._cache == {}
