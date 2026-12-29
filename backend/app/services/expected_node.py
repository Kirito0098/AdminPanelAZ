"""Reject requests aimed at a node other than the one the admin sees in the UI.

The active node is a single panel-wide setting: another tab, another admin, the Telegram bot
or the Mini App can switch it between the moment a page loads and the moment it saves.
Reads are checked too: a list read from another node would later be saved over the shown one.

An admin of the web panel may instead name the node to work with (``X-Work-Node-Id``): the
request then acts on it, and the panel-wide active node stays as it is for everyone else.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import HTTPException, status

from app.models import Node

EXPECTED_NODE_HEADER = "X-Expected-Node-Id"
ACTIVE_NODE_CHANGED_CODE = "active_node_changed"
WORK_NODE_HEADER = "X-Work-Node-Id"
WORK_NODE_UNAVAILABLE_CODE = "work_node_unavailable"

_MAX_ID_DIGITS = 18

_expected_node_id: ContextVar[int | None] = ContextVar("expected_node_id", default=None)
# Node that already passed the check in this request: later lookups must not act on
# another node or raise 409 after the request has changed something.
_confirmed_node_id: ContextVar[int | None] = ContextVar("confirmed_node_id", default=None)


@dataclass
class _WorkNode:
    node_id: int | None
    allowed: bool = False


# Mutable on purpose: sync dependencies run in a copy of the context, so auth can only
# pass its verdict to the endpoint through an object both of them share.
_work_node: ContextVar[_WorkNode | None] = ContextVar("work_node", default=None)


def parse_expected_node_header(raw: str | None) -> int | None:
    value = (raw or "").strip()
    if not value.isascii() or not value.isdigit() or len(value) > _MAX_ID_DIGITS:
        return None
    node_id = int(value)
    return node_id if node_id > 0 else None


def forget_expected_node() -> None:
    """The request switched the active node itself; later lookups in it follow the new node."""
    _expected_node_id.set(None)
    _confirmed_node_id.set(None)


def confirmed_node_id() -> int | None:
    return _confirmed_node_id.get()


def forget_confirmed_node() -> None:
    """A background task checks the node again instead of inheriting the request's check."""
    _confirmed_node_id.set(None)


def allow_work_node() -> None:
    """Auth found a web-panel admin: the node named in the request counts from here on."""
    work = _work_node.get()
    if work is not None:
        work.allowed = True


def work_node_id() -> int | None:
    """Node chosen by the admin for this request; None when absent or not allowed."""
    work = _work_node.get()
    return work.node_id if work is not None and work.allowed else None


def bind_work_node(node_id: int | None) -> None:
    """Take the node from a redeemed admin stream ticket: such requests cannot send headers."""
    work = _work_node.get()
    if work is not None:
        work.node_id = node_id
        work.allowed = True


def confirm_work_node(node: Node) -> None:
    _confirmed_node_id.set(node.id)


def work_node_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": WORK_NODE_UNAVAILABLE_CODE,
            "message": (
                "Выбранный узел больше недоступен для работы: его удалили, отключили "
                "или сделали репликой. Действие не выполнено: выберите другой узел."
            ),
        },
    )


def ensure_expected_node(node: Node) -> None:
    expected = _expected_node_id.get()
    if expected is None:
        return
    if expected == node.id:
        _confirmed_node_id.set(node.id)
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": ACTIVE_NODE_CHANGED_CODE,
            "message": (
                f"Активный узел сменился на «{node.name}» — в другой вкладке, в Telegram-боте "
                "или другим администратором. Действие не выполнено: проверьте узел и повторите."
            ),
            "active_node_id": node.id,
        },
    )


def _header(scope, name: str) -> str | None:
    wanted = name.lower().encode("latin-1")
    return next(
        (value.decode("latin-1") for key, value in scope.get("headers") or [] if key.lower() == wanted),
        None,
    )


class ExpectedNodeMiddleware:
    """Binds ``X-Expected-Node-Id`` and ``X-Work-Node-Id`` of a request for node lookups."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        token = _expected_node_id.set(parse_expected_node_header(_header(scope, EXPECTED_NODE_HEADER)))
        work_token = _work_node.set(_WorkNode(parse_expected_node_header(_header(scope, WORK_NODE_HEADER))))
        try:
            await self.app(scope, receive, send)
        finally:
            _work_node.reset(work_token)
            _expected_node_id.reset(token)
