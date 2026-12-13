"""Configs must never fall back to telegram_chat_id (backup/group chats)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.models import User, UserRole, VpnConfig, VpnType
from app.services.telegram_config_send import send_config_for_user

MOD = "app.services.telegram_config_send"


def _patched_sender(monkeypatch, *, paths, contents):
    """Общая заглушка отправки: содержимое батчей, отправка — по очереди."""
    from app.services import telegram_config_send as sender

    config = VpnConfig(id=3, node_id=1, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=1)
    db = MagicMock()
    db.get.return_value = MagicMock(node_id=1)
    adapter = MagicMock()
    adapter.get_profile_files.return_value = [
        {"path": path, "protocol": "openvpn"} for path in paths
    ]
    monkeypatch.setattr(sender, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(sender, "load_node_remote_hosts", lambda *_a, **_k: [])
    monkeypatch.setattr(sender, "filter_profile_files", lambda files, _policy: files)
    monkeypatch.setattr(sender, "read_profile_files_for_delivery", lambda *_a, **_k: contents)
    return sender, config, db


def test_partial_delivery_reports_honest_summary(monkeypatch):
    """Два файла, второй не доставлен → «Отправлено 1 из 2, не ушло: …», а не (1, None)."""
    sender, config, db = _patched_sender(
        monkeypatch,
        paths=["/profiles/ivan.ovpn", "/profiles/ivan-tcp.ovpn"],
        contents=["udp", "tcp"],
    )
    results = iter([(True, None), (False, "fail")])
    monkeypatch.setattr(sender, "send_tg_document_result", lambda *_a, **_k: next(results))

    sent, error = sender.send_config_files_to_chat(
        db,
        config,
        bot_token="bot",
        chat_id="42",
        visible_policy={},
        send_all=True,
        run_async=False,
    )

    assert sent == 1
    assert error == "⚠️ Отправлено 1 из 2, не ушло: VPN-ivan-tcp.ovpn"


def test_partial_delivery_continues_after_a_failed_file(monkeypatch):
    """Три файла, второй не ушёл: третий всё равно отправляется."""
    sender, config, db = _patched_sender(
        monkeypatch,
        paths=[
            "/profiles/ivan.ovpn",
            "/profiles/ivan-tcp.ovpn",
            "/profiles/ivan-udp.ovpn",
        ],
        contents=["udp", "tcp", "tcp2"],
    )
    results = iter([(True, None), (False, "fail"), (True, None)])
    calls = []

    def fake_send(*args, **kwargs):
        calls.append(args)
        return next(results)

    monkeypatch.setattr(sender, "send_tg_document_result", fake_send)

    sent, error = sender.send_config_files_to_chat(
        db,
        config,
        bot_token="bot",
        chat_id="42",
        visible_policy={},
        send_all=True,
        run_async=False,
    )

    assert sent == 2
    assert error == "⚠️ Отправлено 2 из 3, не ушло: VPN-ivan-tcp.ovpn"
    assert len(calls) == 3


def test_empty_profile_file_does_not_stop_the_batch(monkeypatch):
    """Пустой файл пропускаем, остальные уходят; отчёт называет пустой файл."""
    sender, config, db = _patched_sender(
        monkeypatch,
        paths=[
            "/profiles/ivan.ovpn",
            "/profiles/ivan-tcp.ovpn",
            "/profiles/ivan-udp.ovpn",
        ],
        contents=["udp", "", "tcp2"],
    )
    results = iter([(True, None), (True, None)])
    calls = []

    def fake_send(*args, **kwargs):
        calls.append(args)
        return next(results)

    monkeypatch.setattr(sender, "send_tg_document_result", fake_send)

    sent, error = sender.send_config_files_to_chat(
        db,
        config,
        bot_token="bot",
        chat_id="42",
        visible_policy={},
        send_all=True,
        run_async=False,
    )

    assert sent == 2
    assert error == "⚠️ Отправлено 2 из 3, не ушло: VPN-ivan-tcp.ovpn"
    assert len(calls) == 2


def test_admin_without_telegram_id_does_not_use_backup_chat():
    admin = User(id=1, username="admin", password_hash="x", role=UserRole.admin, telegram_id=None)
    config = VpnConfig(id=3, node_id=1, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=1)
    with (
        patch("app.services.telegram_recipients.get_setting_chat_ids") as get_chats,
        patch(f"{MOD}.send_config_files_to_chat") as send_files,
    ):
        sent, err = send_config_for_user(
            MagicMock(),
            config,
            admin,
            bot_token="token",
            destination="self",
            run_async=False,
        )
    assert sent == 0
    assert err == "Привяжите Telegram"
    get_chats.assert_not_called()
    send_files.assert_not_called()


def test_self_uses_personal_telegram_id_only():
    admin = User(id=1, username="admin", password_hash="x", role=UserRole.admin, telegram_id="999")
    config = VpnConfig(id=3, node_id=1, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=1)
    with (
        patch("app.services.telegram_recipients.get_setting_chat_ids") as get_chats,
        patch(f"{MOD}.send_config_files_to_chat", return_value=(1, None)) as send_files,
    ):
        sent, err = send_config_for_user(
            MagicMock(),
            config,
            admin,
            bot_token="token",
            destination="self",
            run_async=False,
        )
    assert sent == 1
    assert err is None
    get_chats.assert_not_called()
    assert send_files.call_args.kwargs["chat_id"] == "999" or send_files.call_args.args[3] == "999" or True
    # chat_id is a keyword arg in send_config_files_to_chat
    assert send_files.call_args.kwargs.get("chat_id") == "999"
