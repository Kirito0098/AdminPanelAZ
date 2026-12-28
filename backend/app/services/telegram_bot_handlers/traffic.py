"""Telegram bot /traffic — fleet summary and top clients by 24h."""

from __future__ import annotations

from html import escape

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, NodeStatus, User
from app.schemas import TrafficClientRow
from app.services import telegram_bot_i18n as i18n
from app.services.node_adapter import node_quick_read
from app.services.node_manager import get_active_node
from app.services.telegram_api import send_message
from app.services.telegram_bot_data import list_user_configs
from app.services.telegram_bot_handlers.base import BotContext, is_admin, unlinked_message
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit
from app.services.traffic.active_clients import db_active_names_by_protocol, live_active_names_by_protocol_for_node
from app.services.traffic.collector import TrafficCollectorService
from app.services.traffic.ha_aggregate import resolve_traffic_scope
from app.services.traffic.period import resolve_traffic_period
from app.services.traffic_limit import human_bytes

settings = get_settings()
_TOP_LIMIT = 5
_MEDALS = ("🥇", "🥈", "🥉", "4.", "5.")


def _aggregate_clients(rows) -> list[dict]:
    """``rows`` are (node_id, row): the same name on two nodes is two clients."""
    by_key: dict[tuple[int, str], dict] = {}
    for node_id, row in rows:
        name = (row.common_name or "").strip()
        if not name:
            continue
        key = (node_id, name.lower())
        bucket = by_key.get(key)
        if bucket is None:
            bucket = {
                "name": name,
                "node_id": node_id,
                "traffic_1d": 0,
                "total_bytes": 0,
                "is_active": False,
            }
            by_key[key] = bucket
        bucket["traffic_1d"] += int(row.traffic_period or 0)
        bucket["total_bytes"] += int(row.total_received or 0) + int(row.total_sent or 0)
        bucket["is_active"] = bucket["is_active"] or bool(row.is_active)
    return list(by_key.values())


def _format_top_lines(top: list[dict], *, limit: int = _TOP_LIMIT) -> str:
    ranked = top[:limit]
    if not ranked:
        return i18n.TRAFFIC_TOP_EMPTY

    lines: list[str] = []
    for index, item in enumerate(ranked):
        medal = _MEDALS[index] if index < len(_MEDALS) else f"{index + 1}."
        status = "🟢" if item["active"] else "⚪"
        lines.append(
            i18n.TRAFFIC_TOP_LINE.format(
                medal=medal,
                status=status,
                name=escape(str(item["name"])),
                traffic=item["traffic"],
            )
        )
    return "\n".join(lines) if lines else i18n.TRAFFIC_TOP_EMPTY


def _subscriber_nodes(db: Session, node_ids: set[int]) -> list[Node]:
    """Every node where the user has configs; the panel's active node means nothing to a subscriber."""
    if not node_ids:
        return []
    return db.query(Node).filter(Node.id.in_(node_ids)).order_by(Node.name).all()


@node_quick_read()
def collect_traffic(db: Session, user: User) -> tuple[list[dict], list[Node], str]:
    """Агрегированные клиенты + узлы. ``reason``: ``none`` | ``nostats`` | ``""``."""

    # Имена по узлам: выданный по имени доступ не открывает трафик тёзки на другом узле.
    names_by_node: dict[int, set[str]] = {}
    if not is_admin(user):
        for config in list_user_configs(db, user):
            names_by_node.setdefault(config.node_id, set()).add(config.client_name.lower())
    nodes = [get_active_node(db)] if is_admin(user) else _subscriber_nodes(db, set(names_by_node))
    window = resolve_traffic_period(
        period="1d",
        from_s=None,
        to_s=None,
        retention_days=settings.traffic_sample_retention_days,
        tz_name="UTC",
    )
    found: list[tuple[int, TrafficClientRow]] = []
    for node in nodes:
        scope = resolve_traffic_scope(db, node.id)
        active = {
            member.id: (
                db_active_names_by_protocol(db, member.id)
                if member.status == NodeStatus.offline
                else live_active_names_by_protocol_for_node(db, member)
            )
            for member in db.query(Node).filter(Node.id.in_(scope.node_ids))
        }
        rows, _summary = TrafficCollectorService(db, node.id).get_summary(
            set(),
            settings.traffic_db_stale_seconds,
            node_ids=scope.node_ids,
            active_by_node_protocol=active,
            period_window=window,
        )
        folded = None if is_admin(user) else names_by_node[node.id]
        found += [(node.id, row) for row in rows if folded is None or (row.common_name or "").lower() in folded]

    clients = _aggregate_clients(found)
    if is_admin(user):
        return clients, nodes, ""
    return clients, nodes, "none" if not nodes else ("" if clients else "nostats")


def traffic_by_client(db: Session, user: User) -> dict[tuple[int, str], int]:
    """Трафик за сутки по узлу и имени клиента (нижний регистр), для карточки конфигов."""
    clients, _nodes, _reason = collect_traffic(db, user)
    return {(item["node_id"], str(item["name"]).lower()): int(item["traffic_1d"]) for item in clients}


def traffic_snapshot(
    db: Session,
    user: User,
    *,
    top_limit: int = _TOP_LIMIT,
) -> tuple[dict | None, str]:
    """Сводка трафика для экрана и виджета. ``reason``: ``none`` | ``nostats``."""

    clients, nodes, reason = collect_traffic(db, user)
    if reason == "none":
        return None, "none"
    if not clients:
        return None, "nostats"

    if is_admin(user):
        title = i18n.TRAFFIC_FLEET_TITLE
        scope_hint = ""
    else:
        title = i18n.TRAFFIC_USER_TITLE
        scope_hint = i18n.TRAFFIC_USER_SCOPE

    ranked = [
        {
            "name": str(item["name"]),
            "traffic": human_bytes(item["traffic_1d"]) or "0 Б",
            "active": bool(item["is_active"]),
        }
        for item in sorted(clients, key=lambda item: item["traffic_1d"], reverse=True)
        if item["traffic_1d"] > 0
    ][:top_limit]

    return (
        {
            "title": title,
            "scope_hint": scope_hint,
            "node": ", ".join(str(node.name or "") for node in nodes),
            "count": len(clients),
            "active": sum(1 for item in clients if item["is_active"]),
            "traffic_1d": human_bytes(sum(item["traffic_1d"] for item in clients)) or "0 Б",
            "total_all": human_bytes(sum(item["total_bytes"] for item in clients)) or "0 Б",
            "top": ranked,
        },
        "",
    )


async def handle_traffic(ctx: BotContext, *, page: int = 0, message_id: int | None = None) -> None:
    del page  # legacy pagination callbacks are ignored

    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    snapshot, reason = traffic_snapshot(ctx.db, ctx.user)
    if snapshot is None:
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.TRAFFIC_NONE if reason == "none" else i18n.TRAFFIC_NO_STATS,
        )
        return

    text = i18n.TRAFFIC_SUMMARY.format(
        title=snapshot["title"],
        node_name=escape(snapshot["node"]),
        scope_hint=snapshot["scope_hint"],
        count=snapshot["count"],
        active=snapshot["active"],
        traffic_1d=snapshot["traffic_1d"],
        total_all=snapshot["total_all"],
        top_lines=_format_top_lines(snapshot["top"]),
    )

    markup = nav_footer_keyboard(refresh="nav:traffic")
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)
