"""Бот: конфиги абонента со всех его узлов, а не только с активного.

Жалоба: «пользователь не может переключиться между узлами» — в боте список
`/configs` фильтровался по активному узлу панели, поэтому конфиги на остальных
узлах были невидимы, а переход по ним отвечал «конфиг не найден».
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserConfigAccess, UserRole, VpnConfig, VpnType
from app.services import node_adapter, telegram_bot_data
from app.services.node_manager import set_active_node_id
from app.services.profile_files import profile_files_batch_key
from app.services.telegram_bot_handlers import configs as handler
from app.services.telegram_bot_handlers import traffic as traffic_handler
from app.services.telegram_bot_handlers.base import BotContext, load_telegram_bot_settings_snapshot


class FakeAdapter:
    """Узел-заглушка: один профиль на клиента, путь содержит имя узла."""

    def __init__(self, node_name: str) -> None:
        self.node_name = node_name
        self.calls: list[tuple[str, VpnType]] = []

    def _files(self, client_name: str) -> list[dict[str, str]]:
        return [
            {
                "path": f"/profiles/{self.node_name}/{client_name}.ovpn",
                "protocol": "openvpn",
                "variant": "antizapret-udp",
            }
        ]

    def get_profile_files(self, client_name: str, vpn_type: VpnType) -> list[dict[str, str]]:
        self.calls.append((client_name, vpn_type))
        return self._files(client_name)

    def get_profile_files_batch(self, clients):
        return {profile_files_batch_key(name, vpn_type): self._files(name) for name, vpn_type in clients}


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _fresh_files_cache():
    handler._files_cache.clear()
    yield
    handler._files_cache.clear()


@pytest.fixture()
def nodes(db):
    germany = Node(
        name="Germany", host="127.0.0.1", port=9100, api_key_hash="h", api_key_encrypted="e",
        status=NodeStatus.online, is_local=True, node_kind="vpn", node_metadata="{}",
    )
    usa = Node(
        name="USA", host="127.0.0.2", port=9100, api_key_hash="h", api_key_encrypted="e",
        status=NodeStatus.online, is_local=False, node_kind="vpn", node_metadata="{}",
    )
    db.add_all([germany, usa])
    db.commit()
    db.refresh(germany)
    db.refresh(usa)
    set_active_node_id(db, germany.id)
    db.commit()
    return germany, usa


@pytest.fixture()
def user(db):
    row = User(username="ivan", password_hash="x", role=UserRole.user, telegram_id="111", is_active=True)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.fixture()
def configs(db, nodes, user):
    germany, usa = nodes
    local = VpnConfig(node_id=germany.id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=user.id)
    remote = VpnConfig(node_id=usa.id, client_name="ivan-usa", vpn_type=VpnType.openvpn, owner_id=user.id)
    db.add_all([local, remote])
    db.commit()
    db.refresh(local)
    db.refresh(remote)
    shadow = VpnConfig(
        node_id=usa.id,
        client_name="ivan-shadow",
        vpn_type=VpnType.openvpn,
        owner_id=user.id,
        ha_primary_config_id=local.id,
    )
    db.add(shadow)
    db.commit()
    return local, remote


@pytest.fixture()
def ctx(db, user):
    return BotContext(
        db=db,
        bot_token="bot",
        chat_id=1,
        telegram_user_id="111",
        user=user,
        settings=load_telegram_bot_settings_snapshot(db),
    )


def test_list_user_configs_spans_all_nodes(db, nodes, user, configs):
    germany, usa = nodes

    rows = [(config.client_name, config.node_id) for config in telegram_bot_data.list_user_configs(db, user)]

    assert rows == [("ivan", germany.id), ("ivan-usa", usa.id)]


def test_accessible_config_is_found_on_a_non_active_node(ctx, nodes, configs):
    _local, remote = configs

    found = asyncio.run(handler._get_accessible_config(ctx, remote.id))

    assert found is not None and found.id == remote.id


def test_profile_groups_are_read_from_the_config_node(ctx, nodes, configs, monkeypatch):
    _local, remote = configs
    germany, usa = nodes
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: FakeAdapter("USA")}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])

    groups = handler._load_profile_groups(ctx, remote)

    assert adapters[usa.id].calls == [("ivan-usa", VpnType.openvpn)]
    assert adapters[germany.id].calls == []
    assert [group.key for group in groups] == ["ovpn"]


def test_profile_groups_report_a_missing_node(ctx, nodes, configs, monkeypatch):
    _local, remote = configs
    remote.node_id = 999
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda _node: pytest.fail("узла нет"))

    with pytest.raises(handler._ConfigNodeError):
        handler._load_profile_groups(ctx, remote)


def test_config_file_is_sent_from_the_config_node(ctx, nodes, configs, monkeypatch):
    _local, remote = configs
    germany, usa = nodes
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: FakeAdapter("USA")}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])
    sent: list[str | None] = []

    def fake_send(_db, _config, _user, *, bot_token, path, chat_id_override, run_async, **_kwargs):
        sent.append(path)
        return 1, None

    async def fake_edit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(handler, "send_config_for_user", fake_send)
    monkeypatch.setattr(handler, "send_or_edit", fake_edit)

    asyncio.run(handler.handle_config_file_send(ctx, remote.id, 0))

    assert sent == ["/profiles/USA/ivan-usa.ovpn"]
    assert adapters[germany.id].calls == []


def test_config_file_send_reports_partial_delivery_honestly(ctx, nodes, configs, monkeypatch):
    """При sent>0 и ошибке бот не утверждает, что файл отправлен, а передаёт отчёт."""
    _local, remote = configs
    germany, usa = nodes
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: FakeAdapter("USA")}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])
    sent_messages: list[str] = []

    async def fake_send_message(_token, _chat_id, text, **_kwargs):
        sent_messages.append(text)
        return True

    monkeypatch.setattr(handler, "send_message", fake_send_message)
    monkeypatch.setattr(
        handler,
        "send_config_for_user",
        lambda *_a, **_k: (1, "partial-report"),
    )

    asyncio.run(handler.handle_config_file_send(ctx, remote.id, 0))

    assert sent_messages == ["partial-report"]


def test_empty_profile_file_is_not_sent_to_telegram(db, nodes, configs, monkeypatch):
    from app.models import User, UserRole
    from app.services import telegram_config_send as sender

    _germany, usa = nodes
    _local, remote = configs
    user = db.query(User).filter(User.username == "ivan").first()
    assert user.role == UserRole.user

    adapter = FakeAdapter("USA")
    adapter._files = lambda client_name: [  # type: ignore[method-assign]
        {"path": f"/profiles/USA/{client_name}.ovpn", "protocol": "openvpn", "variant": "antizapret-udp"}
    ]
    monkeypatch.setattr(sender, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(sender, "read_profile_files_for_delivery", lambda *_a, **_k: [""])
    monkeypatch.setattr(sender, "send_tg_document_result", lambda *_a, **_k: pytest.fail("пустой файл не отправляем"))

    sent, error = sender.send_config_for_user(
        db,
        remote,
        user,
        bot_token="bot",
        chat_id_override=user.telegram_id,
        run_async=False,
    )

    assert sent == 0
    assert error == sender.EMPTY_PROFILE_FILE_ERROR
    assert usa.id == remote.node_id


def test_send_all_reads_profile_contents_in_one_batch_request(db, nodes, configs, monkeypatch):
    from app.services import telegram_config_send as sender

    _germany, _usa = nodes
    _local, remote = configs
    user = db.query(User).filter(User.username == "ivan").first()

    adapter = FakeAdapter("USA")
    adapter._files = lambda client_name: [  # type: ignore[method-assign]
        {"path": f"/profiles/USA/{client_name}.ovpn", "protocol": "openvpn", "variant": "antizapret-udp"},
        {"path": f"/profiles/USA/{client_name}-tcp.ovpn", "protocol": "openvpn", "variant": "antizapret-tcp"},
    ]
    monkeypatch.setattr(sender, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(sender, "load_node_remote_hosts", lambda *_a, **_k: [])
    batch = MagicMock(return_value=["udp-profile", "tcp-profile"])
    monkeypatch.setattr(sender, "read_profile_files_for_delivery", batch)
    monkeypatch.setattr(sender, "send_tg_document_result", lambda *_a, **_k: (True, None))

    sent, error = sender.send_config_for_user(
        db,
        remote,
        user,
        bot_token="bot",
        chat_id_override=user.telegram_id,
        send_all=True,
        run_async=False,
    )

    assert (sent, error) == (2, None)
    batch.assert_called_once()
    assert batch.call_args.args[1] == [
        "/profiles/USA/ivan-usa.ovpn",
        "/profiles/USA/ivan-usa-tcp.ovpn",
    ]


def test_group_keyboard_hides_the_protocol_button_for_a_single_protocol():
    from app.services.telegram_profile_ui import ProfileFileEntry, ProfileFileGroup

    group = ProfileFileGroup(
        key="ovpn",
        emoji="🔐",
        title="OpenVPN",
        files=[
            ProfileFileEntry(index=0, file={"path": "/a.ovpn", "protocol": "openvpn"}),
            ProfileFileEntry(index=1, file={"path": "/b.ovpn", "protocol": "openvpn"}),
        ],
    )

    single = handler._config_group_keyboard(1, group, show_protocols=False)
    texts = [button["text"] for row in single["inline_keyboard"] for button in row]
    assert handler.i18n.BTN_CONFIG_BACK not in texts
    assert handler.i18n.BTN_ALL_CONFIGS in texts

    multi = handler._config_group_keyboard(1, group, show_protocols=True)
    texts = [button["text"] for row in multi["inline_keyboard"] for button in row]
    assert handler.i18n.BTN_CONFIG_BACK in texts


def test_parse_configs_callback_reads_the_node(nodes):
    _germany, usa = nodes

    assert handler.parse_configs_callback(f"configs:1:wg:{usa.id}") == (1, "wg_awg", usa.id)
    assert handler.parse_configs_callback(f"configs:1:awg:{usa.id}") == (1, "wg_awg", usa.id)
    assert handler.parse_configs_callback(f"configs:1:awg2:{usa.id}") == (1, "awg2", usa.id)
    assert handler.parse_configs_callback("configs:0:all") == (0, "all", 0)


def test_profile_groups_merge_wg_awg_and_keep_awg2_separate():
    from app.services.telegram_profile_ui import (
        build_profile_file_groups,
        classify_config_profile_groups,
        format_config_protocol_badge,
        protocol_group_key,
    )

    assert classify_config_profile_groups(
        [{"protocol": "wireguard"}], VpnType.wireguard
    ) == frozenset({"wg_awg"})
    assert classify_config_profile_groups(
        [{"protocol": "amneziawg"}], VpnType.wireguard
    ) == frozenset({"wg_awg"})
    assert classify_config_profile_groups(
        [{"protocol": "amneziawg2"}], VpnType.amneziawg2
    ) == frozenset({"awg2"})
    assert classify_config_profile_groups(
        [{"protocol": "openvpn"}], VpnType.openvpn
    ) == frozenset({"ovpn"})

    assert format_config_protocol_badge(frozenset({"wg_awg"})) == ("🛡️", "WG/AWG 1.5")
    assert format_config_protocol_badge(frozenset({"awg2"})) == ("🌀", "AWG 2.0")
    assert protocol_group_key("amneziawg2") == "awg2"
    assert protocol_group_key("amneziawg") == "wg_awg"

    groups = build_profile_file_groups(
        "ivan",
        [
            {"path": "/profiles/ivan.conf", "protocol": "wireguard"},
            {"path": "/profiles/ivan-am.conf", "protocol": "amneziawg2"},
        ],
    )
    assert [(group.key, group.title) for group in groups] == [
        ("wg_awg", "WG/AWG 1.5"),
        ("awg2", "AWG 2.0"),
    ]


def test_protocol_counts_use_one_bucket_per_config():
    counts = handler._count_by_protocol(
        [SimpleNamespace(id=item) for item in (1, 2, 3, 4)],
        {
            1: frozenset({"wg_awg"}),
            2: frozenset({"wg_awg"}),
            3: frozenset({"awg2"}),
            4: frozenset(),
            5: frozenset({"ovpn"}),  # конфиг другого узла в счётчик не входит
        },
    )

    assert counts == {"ovpn": 0, "wg_awg": 2, "awg2": 1}


def test_node_without_profile_files_is_marked_in_the_switcher(nodes, configs):
    germany, usa = nodes
    local, remote = configs

    markup = handler._configs_keyboard(
        [local],
        page=0,
        filter_key="all",
        protocol_map={local.id: frozenset({"ovpn"})},
        node_labels={germany.id: "Germany", usa.id: "USA"},
        all_configs=[local, remote],
    )

    labels = [button["text"] for row in markup["inline_keyboard"] for button in row if "callback_data" in button]
    assert any(text.startswith("⚠️ USA (1)") for text in labels)
    assert any(text.endswith("Germany (1)") and not text.startswith("⚠️") for text in labels)


def test_selecting_a_node_without_files_explains_why(ctx, nodes, configs, monkeypatch):
    _germany, usa = nodes
    sent: list[str] = []

    async def fake_send(_token, _chat, text, **_kwargs):
        sent.append(text)

    monkeypatch.setattr(handler, "send_message", fake_send)
    monkeypatch.setattr(handler, "_load_config_protocol_map", lambda _ctx, items: {
        item.id: frozenset({"ovpn"}) if item.node_id != usa.id else frozenset() for item in items
    })

    asyncio.run(handler.handle_configs(ctx, node_id=usa.id))

    # Абоненту не показываем технические инструкции администратора.
    assert sent and "Напишите администратору" in sent[0]
    assert "Пересоздать профили" not in sent[0]


def test_unavailable_node_is_named_instead_of_no_files(ctx, nodes, configs, monkeypatch):
    germany, usa = nodes
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: BatchFailingAdapter("USA", TimeoutError())}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(handler, "resolve_effective_visible_vpn_profiles", lambda db, user: _policy())
    shown: list[str] = []

    async def fake_edit(_ctx, text, **_kwargs):
        shown.append(text)

    async def fake_send(_token, _chat, text, **_kwargs):
        shown.append(text)

    monkeypatch.setattr(handler, "send_or_edit", fake_edit)
    monkeypatch.setattr(handler, "send_message", fake_send)

    asyncio.run(handler.handle_configs(ctx))
    asyncio.run(handler.handle_configs(ctx, node_id=usa.id))

    assert "USA" in shown[0] and "Germany" not in shown[0].split("\n")[-1]
    assert shown[1] == handler.i18n.CONFIG_NODE_UNAVAILABLE_USER


def test_configs_preview_numbers_rows_from_one(nodes, configs):
    germany, _usa = nodes
    local, _remote = configs

    text = handler._configs_preview(
        [local],
        0,
        {local.id: frozenset({"ovpn"})},
        labels={germany.id: "Germany"},
    )

    assert text.startswith("1. ")
    assert "· Germany" not in text


def test_configs_keyboard_offers_a_node_filter(nodes, configs):
    germany, usa = nodes
    local, remote = configs

    markup = handler._configs_keyboard(
        [local, remote],
        page=0,
        filter_key="all",
        protocol_map={local.id: frozenset({"ovpn"}), remote.id: frozenset({"ovpn"})},
        node_labels={germany.id: "Germany", usa.id: "USA"},
        node_id=0,
    )

    callbacks = [
        button.get("callback_data")
        for row in markup["inline_keyboard"]
        for button in row
        if button.get("callback_data")
    ]
    assert "configs:0:all:0" in callbacks
    assert f"configs:0:all:{germany.id}" in callbacks
    assert f"configs:0:all:{usa.id}" in callbacks


class BatchFailingAdapter(FakeAdapter):
    """Узел, у которого batch-эндпоинт падает выбранным исключением."""

    def __init__(self, node_name: str, error: Exception) -> None:
        super().__init__(node_name)
        self.error = error

    def get_profile_files_batch(self, clients):
        raise self.error


def _policy():
    from app.services.vpn_profile_visibility import full_subscriber_policy

    return full_subscriber_policy()


@pytest.mark.parametrize(
    ("error", "expected_calls", "expected_groups"),
    [
        (TimeoutError("agent timeout"), [], None),
        (
            HTTPException(status_code=404, detail={"code": "node_error", "message": "Not Found"}),
            [("ivan-usa", VpnType.openvpn)],
            frozenset({"ovpn"}),
        ),
    ],
)
def test_batch_failure_handling(ctx, nodes, configs, monkeypatch, error, expected_calls, expected_groups):
    _local, remote = configs
    germany, usa = nodes
    adapter = BatchFailingAdapter("USA", error)
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: adapter}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(handler, "resolve_effective_visible_vpn_profiles", lambda db, user: _policy())

    protocol_map = handler._load_config_protocol_map(ctx, [remote])

    assert adapter.calls == expected_calls
    assert protocol_map.get(remote.id) == expected_groups


def test_handle_configs_filters_by_the_selected_node(ctx, nodes, configs, monkeypatch):
    _germany, usa = nodes
    captured: dict[str, str] = {}

    async def fake_edit(_ctx, text, *, markup=None, message_id=None):
        captured["text"] = text

    monkeypatch.setattr(handler, "send_or_edit", fake_edit)
    monkeypatch.setattr(
        handler,
        "_load_config_protocol_map",
        lambda _ctx, items: {item.id: frozenset({"ovpn"}) for item in items},
    )

    asyncio.run(handler.handle_configs(ctx, node_id=usa.id))

    assert "ivan-usa" in captured["text"]
    assert "<code>ivan</code>" not in captured["text"]


# --- P3: сетевой вызов к узлу без открытой SQLite-транзакции ---

def test_node_health_runs_without_open_transaction(ctx, nodes, monkeypatch):
    from app.services.telegram_bot_handlers import nodes as nodes_handler

    germany, _usa = nodes
    seen: list[bool] = []

    def fake_health(_node):
        seen.append(ctx.db.in_transaction())
        return {"status": "online", "awg2_installed": False}

    async def no_detail(*_args, **_kwargs):
        return None

    monkeypatch.setattr(nodes_handler, "check_node_health", fake_health)
    monkeypatch.setattr(nodes_handler, "is_admin", lambda _user: True)
    monkeypatch.setattr(nodes_handler, "handle_node_detail", no_detail)

    asyncio.run(nodes_handler.handle_node_health(ctx, germany.id))

    assert seen == [False], seen


def test_dashboard_summary_runs_without_open_transaction(db, user, nodes, monkeypatch):
    seen: list[bool] = []

    def note():
        seen.append(db.in_transaction())
        return []

    adapter = SimpleNamespace(
        parse_openvpn_status=note,
        parse_wireguard_status=lambda: [],
        get_server_ip=lambda: "10.0.0.1",
    )
    monkeypatch.setattr(telegram_bot_data, "get_active_adapter", lambda _db: adapter)

    telegram_bot_data.build_dashboard_summary(db, user)

    assert seen == [False], seen


def test_server_status_block_runs_without_open_transaction(db, nodes, monkeypatch):
    seen: list[bool] = []

    def note_metrics(**_kwargs):
        seen.append(db.in_transaction())
        return {}

    def note_live(**_kwargs):
        seen.append(db.in_transaction())
        return {}

    adapter = SimpleNamespace(
        get_server_metrics=note_metrics,
        get_server_live_throughput=note_live,
    )
    monkeypatch.setattr(telegram_bot_data, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        telegram_bot_data,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: True),
    )

    telegram_bot_data.build_server_status_block(db)

    assert seen == [False, False], seen


def test_config_file_send_reports_node_read_error(ctx, nodes, configs, monkeypatch):
    _local, remote = configs

    class BrokenAdapter(FakeAdapter):
        def get_profile_files(self, client_name, vpn_type):
            raise RuntimeError("node down")

    monkeypatch.setattr(handler, "get_adapter_for_node", lambda _node: BrokenAdapter("USA"))
    sent_messages: list[str] = []

    async def fake_send_message(_token, _chat_id, text, **_kwargs):
        sent_messages.append(text)
        return True

    monkeypatch.setattr(handler, "send_message", fake_send_message)

    asyncio.run(handler.handle_config_file_send(ctx, remote.id, 0))

    assert sent_messages == [handler.i18n.CONFIG_NODE_UNAVAILABLE_USER]


def test_config_file_send_passes_preloaded_files_and_fetches_once(ctx, nodes, configs, monkeypatch):
    _local, remote = configs
    germany, usa = nodes
    adapters = {germany.id: FakeAdapter("Germany"), usa.id: FakeAdapter("USA")}
    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: adapters[node.id])
    calls: list[tuple] = []

    def fake_send(_db, _config, _user, **kwargs):
        calls.append(kwargs)
        return 1, None

    async def fake_edit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(handler, "send_config_for_user", fake_send)
    monkeypatch.setattr(handler, "send_or_edit", fake_edit)

    asyncio.run(handler.handle_config_file_send(ctx, remote.id, 0))

    assert len(adapters[usa.id].calls) == 1
    assert calls and calls[0]["path"] == "/profiles/USA/ivan-usa.ovpn"
    assert [item.get("path") for item in calls[0]["files"]] == ["/profiles/USA/ivan-usa.ovpn"]


def test_send_config_commits_before_node_profile_read(db, nodes, configs, monkeypatch):
    from app.services import telegram_config_send as sender

    _germany, usa = nodes
    _local, remote = configs
    user = db.query(User).filter(User.username == "ivan").first()
    adapter = FakeAdapter("USA")
    monkeypatch.setattr(sender, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(sender, "load_node_remote_hosts", lambda *_a, **_k: [])
    seen: list[bool] = []

    def read_batch(*_args, **_kwargs):
        seen.append(db.in_transaction())
        return ["profile"]

    monkeypatch.setattr(sender, "read_profile_files_for_delivery", read_batch)
    monkeypatch.setattr(sender, "send_tg_document_result", lambda *_a, **_k: (True, None))

    sent, error = sender.send_config_for_user(
        db,
        remote,
        user,
        bot_token="bot",
        chat_id_override=user.telegram_id,
        run_async=False,
    )

    assert (sent, error) == (1, None)
    assert seen == [False]


def test_bot_reads_from_the_node_are_short(ctx, nodes, configs, monkeypatch):
    """All bot updates share one queue: a hung node must not hold it for the full HTTP timeout."""
    limits: list[float] = []

    class Adapter(FakeAdapter):
        def _files(self, client_name):
            limits.append(node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read)
            return super()._files(client_name)

    monkeypatch.setattr(handler, "get_adapter_for_node", lambda node: Adapter(node.name))

    handler._fetch_profile_files(ctx, configs[0])
    # Список опрашивает оба узла один раз; повторное открытие страницы узлы не трогает.
    handler._load_config_protocol_map(ctx, list(configs))
    handler._load_config_protocol_map(ctx, list(configs))

    assert limits == [node_adapter.QUICK_READ_TIMEOUT_SECONDS] * 3


def test_name_grant_does_not_reach_a_namesake_on_another_node(db, nodes, user, configs, ctx, monkeypatch):
    """Доступ выдан по имени без узла: бот не показывает и не отдаёт тёзку с неактивного узла."""
    germany, usa = nodes
    _local, mine_on_usa = configs
    stranger = User(username="petr", password_hash="x", role=UserRole.user, is_active=True)
    db.add(stranger)
    db.flush()
    granted, namesake = (
        VpnConfig(node_id=node.id, client_name="shared", vpn_type=VpnType.openvpn, owner_id=stranger.id)
        for node in nodes
    )
    db.add_all([granted, namesake, UserConfigAccess(user_id=user.id, config_group="shared")])
    db.commit()

    visible = {config.id for config in telegram_bot_data.list_user_configs(db, user)}
    assert granted.id in visible and mine_on_usa.id in visible
    assert namesake.id not in visible
    assert asyncio.run(handler._get_accessible_config(ctx, granted.id)) is not None
    assert asyncio.run(handler._get_accessible_config(ctx, namesake.id)) is None

    monkeypatch.setattr(traffic_handler, "live_active_names_by_protocol_for_node", lambda _db, _node: {})
    monkeypatch.setattr(
        traffic_handler.TrafficCollectorService,
        "get_summary",
        lambda *_a, **_k: ([SimpleNamespace(common_name="shared")], None),
    )
    monkeypatch.setattr(traffic_handler, "_aggregate_clients", lambda found: [node_id for node_id, _row in found])
    assert traffic_handler.collect_traffic(db, user)[0] == [germany.id]
