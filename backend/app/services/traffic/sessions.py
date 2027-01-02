"""Client VPN session breakdown for traffic monitoring."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.services.protocols import protocol_from_profile
from app.models import TrafficSessionState
from app.services.ip_geo import lookup_ips_geo, normalize_client_ip, parse_client_endpoint

# «Детали клиента» показывают только самые свежие адреса: на установках с мобильными
# IP у клиента за 30 дней накапливаются сотни источников. Остальные отдаются
# счётчиком sources_total/sources_truncated, чтобы урезание не выглядело потерей.
DEFAULT_SOURCES_LIMIT = 100


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _fetch_session_rows(
    db: Session,
    scope_ids: list[int],
    client: str,
):
    """Read only the columns the breakdown needs (no ORM objects for whole history)."""
    return (
        db.query(
            TrafficSessionState.node_id,
            TrafficSessionState.profile,
            TrafficSessionState.real_address,
            TrafficSessionState.virtual_address,
            TrafficSessionState.last_bytes_received,
            TrafficSessionState.last_bytes_sent,
            TrafficSessionState.is_active,
            TrafficSessionState.last_seen_at,
        )
        .filter(
            TrafficSessionState.node_id.in_(scope_ids),
            func.lower(TrafficSessionState.common_name) == client.lower(),
        )
        .all()
    )


def fetch_client_sessions(
    db: Session,
    node_ids: int | list[int],
    client_name: str,
    *,
    node_names: dict[int, str] | None = None,
    protocol: str = "all",
    sources_limit: int = DEFAULT_SOURCES_LIMIT,
    allow_geo_network: bool = False,
) -> dict:
    scope_ids = [node_ids] if isinstance(node_ids, int) else list(node_ids)
    node_names = node_names or {}
    ha_aggregated = len(scope_ids) > 1
    client = (client_name or "").strip()
    if not client:
        return {"error": "client is required"}

    limit = max(1, int(sources_limit or DEFAULT_SOURCES_LIMIT))
    rows = _fetch_session_rows(db, scope_ids, client)

    if protocol != "all":
        rows = [r for r in rows if protocol_from_profile(r.profile) == protocol]
    total_sessions = len(rows)
    node_stats: dict[int, dict] = {}
    by_ip: dict[str, dict] = defaultdict(
        lambda: {
            "client_ip": "",
            "display_address": None,
            "sessions_count": 0,
            "virtual_addresses": set(),
            "total_bytes": 0,
            "first_seen_at": None,
            "last_seen_at": None,
            "is_active": False,
        }
    )
    virtual_addresses: set[str] = set()

    for row in rows:
        endpoint = parse_client_endpoint(row.real_address)
        client_ip = normalize_client_ip(row.real_address)
        bucket = by_ip[client_ip]
        bucket["client_ip"] = client_ip
        bucket["sessions_count"] += 1

        node_stat = node_stats.get(row.node_id)
        if node_stat is None:
            node_stat = {
                "node_id": row.node_id,
                "node_name": node_names.get(row.node_id) or f"node-{row.node_id}",
                "sessions_count": 0,
                "total_bytes": 0,
                "is_active": False,
            }
            node_stats[row.node_id] = node_stat
        node_stat["sessions_count"] += 1
        node_stat["total_bytes"] += int(row.last_bytes_received or 0) + int(row.last_bytes_sent or 0)
        if row.is_active:
            node_stat["is_active"] = True
        if endpoint["display_address"] and not bucket["display_address"]:
            bucket["display_address"] = endpoint["display_address"]
        if row.virtual_address:
            bucket["virtual_addresses"].add(row.virtual_address.strip())
            virtual_addresses.add(row.virtual_address.strip())
        rx = int(row.last_bytes_received or 0)
        tx = int(row.last_bytes_sent or 0)
        bucket["total_bytes"] += rx + tx
        seen_at = row.last_seen_at
        if seen_at:
            if bucket["first_seen_at"] is None or seen_at < bucket["first_seen_at"]:
                bucket["first_seen_at"] = seen_at
            if bucket["last_seen_at"] is None or seen_at > bucket["last_seen_at"]:
                bucket["last_seen_at"] = seen_at
        if row.is_active:
            bucket["is_active"] = True

    # Newest connections first so «Последний раз» reads chronologically.
    all_sources = sorted(
        by_ip.values(),
        key=lambda item: (
            item["last_seen_at"] is not None,
            item["last_seen_at"] or datetime.min,
            int(item["sessions_count"] or 0),
            int(item["total_bytes"] or 0),
        ),
        reverse=True,
    )
    sources_total = len(all_sources)
    sources_truncated = max(0, sources_total - limit)
    sources = all_sources[:limit]

    for item in sources:
        item["virtual_addresses"] = sorted(item["virtual_addresses"])

    total_bytes_all = sum(int(item["total_bytes"] or 0) for item in all_sources)
    # Гео — только для отдаваемых строк и без сетевых вызовов: внешний ip-api
    # на сотни исторических IP вешал запрос на минуты (см. cidr_traffic-03-F1).
    geo_by_ip = (
        lookup_ips_geo(
            [item["client_ip"] for item in sources], allow_network=allow_geo_network
        )
        if sources
        else {}
    )
    by_source = []
    for item in sources:
        share = (int(item["total_bytes"] or 0) / total_bytes_all * 100) if total_bytes_all > 0 else 0.0
        lookup_ip = (item["client_ip"] or "").strip("[]")
        geo = geo_by_ip.get(lookup_ip, {})
        by_source.append({
            "client_ip": item["client_ip"],
            "display_address": item["display_address"],
            "city": geo.get("city"),
            "country": geo.get("country"),
            "isp": geo.get("isp"),
            "location_label": geo.get("location_label"),
            "geo_label": geo.get("geo_label"),
            "sessions_count": int(item["sessions_count"] or 0),
            "virtual_addresses": item["virtual_addresses"],
            "total_bytes": int(item["total_bytes"] or 0),
            "first_seen_at": _iso(item["first_seen_at"]),
            "last_seen_at": _iso(item["last_seen_at"]),
            "is_active": bool(item["is_active"]),
            "share_percent": round(share, 1),
        })

    nodes = None
    if ha_aggregated:
        nodes = sorted(
            node_stats.values(),
            key=lambda item: int(item["total_bytes"] or 0),
            reverse=True,
        )

    return {
        "client": client,
        "total_sessions": total_sessions,
        "unique_sources": sources_total,
        "sources_total": sources_total,
        "sources_truncated": sources_truncated,
        "unique_virtual_addresses": len(virtual_addresses),
        "by_source": by_source,
        # Устаревшее поле: оставлено на один релиз пустым для внешних скриптов,
        # которые ещё читают recent_sessions (cidr_traffic-03-F8). Удалить в 2.28.
        "recent_sessions": [],
        "ha_aggregated": ha_aggregated,
        "nodes": nodes,
    }
