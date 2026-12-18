"""One proxy_agent endpoint (host:port) may belong to only one proxy node card."""

from __future__ import annotations

import ipaddress

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import Node

NODE_KIND_PROXY = "proxy"


def normalize_agent_host(host: str) -> str:
    value = (host or "").strip()
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    value = value.rstrip(".").lower()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return value


def _endpoint_key(host: str, port: int) -> tuple[str, int]:
    return normalize_agent_host(host), int(port)


def _proxy_nodes(db: Session) -> list[Node]:
    return db.query(Node).filter(Node.node_kind == NODE_KIND_PROXY, Node.is_local.is_(False)).all()


def require_unique_proxy_endpoint(db: Session, *, host: str, port: int, node: Node | None = None) -> None:
    key = _endpoint_key(host, port)
    if node is not None and _endpoint_key(node.host, node.port) == key:
        return
    for other in _proxy_nodes(db):
        if node is not None and other.id == node.id:
            continue
        if _endpoint_key(other.host, other.port) == key:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Этот прокси-сервер уже добавлен как узел «{other.name}». "
                    "Один прокси-сервер управляется одной карточкой: несколько внешних IP "
                    "на одном прокси пока не поддерживаются."
                ),
            )


def duplicate_proxy_node_ids(db: Session) -> set[int]:
    """Ids of proxy cards that share an agent endpoint with another proxy card (legacy data)."""
    groups: dict[tuple[str, int], list[int]] = {}
    for node in _proxy_nodes(db):
        groups.setdefault(_endpoint_key(node.host, node.port), []).append(node.id)
    return {node_id for ids in groups.values() if len(ids) > 1 for node_id in ids}
