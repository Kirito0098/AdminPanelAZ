"""Traffic of one panel user, split by their configs."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import UserTrafficSample, UserTrafficStatProtocol, VpnConfig
from app.schemas import UserTrafficStatRow, UserTrafficTotals
from app.services.traffic.collector import _summary_protocol_key
from app.services.traffic.ha_aggregate import resolve_traffic_scope
from app.services.traffic.sample_query import created_at_not_indexed

_NAME_CHUNK = 500
_SUM_FIELDS = (
    "total_received",
    "total_sent",
    "total_received_vpn",
    "total_sent_vpn",
    "total_received_antizapret",
    "total_sent_antizapret",
    "total_sessions",
)


def collect_user_traffic(
    db: Session, user_id: int, *, since_utc: datetime, until_utc: datetime, tz_name: str = "UTC"
) -> tuple[list[UserTrafficStatRow], UserTrafficTotals]:
    """One row per config; HA replicas are added to the primary's row.

    A plan gives one client name to several protocols, so traffic is matched by name and protocol.
    """
    configs = (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id == user_id, VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.client_name, VpnConfig.node_id)
        .all()
    )
    scopes = {node_id: resolve_traffic_scope(db, node_id).node_ids for node_id in {c.node_id for c in configs}}
    node_ids = sorted({node_id for scope in scopes.values() for node_id in scope})
    names = sorted({config.client_name for config in configs})

    stats: dict[tuple[int, str, str], list[UserTrafficStatProtocol]] = {}
    period: dict[tuple[int, str, str], list[tuple[str, int, int]]] = {}
    # shortcut: today's UTC offset for the whole period, split by offset (traffic/chart.py) if DST days matter.
    offset = datetime.now(ZoneInfo(tz_name)).utcoffset() or timedelta()
    day = func.strftime(
        "%Y-%m-%d", UserTrafficSample.created_at, f"{int(offset.total_seconds() // 60):+d} minutes"
    )
    created_at = created_at_not_indexed()
    for start in range(0, len(names), _NAME_CHUNK):
        chunk = names[start : start + _NAME_CHUNK]
        for stat in db.query(UserTrafficStatProtocol).filter(
            UserTrafficStatProtocol.node_id.in_(node_ids), UserTrafficStatProtocol.common_name.in_(chunk)
        ):
            stats.setdefault((stat.node_id, stat.common_name, _summary_protocol_key(stat.protocol_type)), []).append(stat)
        for node_id, name, protocol, date, received, sent in (
            db.query(
                UserTrafficSample.node_id,
                UserTrafficSample.common_name,
                UserTrafficSample.protocol_type,
                day,
                func.sum(func.coalesce(UserTrafficSample.delta_received, 0)),
                func.sum(func.coalesce(UserTrafficSample.delta_sent, 0)),
            )
            .filter(
                UserTrafficSample.node_id.in_(node_ids),
                UserTrafficSample.common_name.in_(chunk),
                created_at >= since_utc,
                created_at < until_utc,
            )
            .group_by(UserTrafficSample.node_id, UserTrafficSample.common_name, UserTrafficSample.protocol_type, day)
        ):
            period.setdefault((node_id, name, _summary_protocol_key(protocol)), []).append(
                (date, int(received or 0), int(sent or 0))
            )

    rows: list[UserTrafficStatRow] = []
    totals = UserTrafficTotals()
    counted: set[tuple[tuple[int, ...], str, str]] = set()
    for config in configs:
        scope = scopes[config.node_id]
        keys = [(node_id, config.client_name, config.vpn_type.value) for node_id in scope]
        found = [stat for key in keys for stat in stats.get(key, ())]
        sums = {field: sum(int(getattr(stat, field) or 0) for stat in found) for field in _SUM_FIELDS}
        received = sent = 0
        daily: dict[str, int] = {}
        for key in keys:
            for date, day_received, day_sent in period.get(key, ()):
                received += day_received
                sent += day_sent
                daily[date] = daily.get(date, 0) + day_received + day_sent
        rows.append(
            UserTrafficStatRow(
                node_id=config.node_id,
                client_name=config.client_name,
                vpn_type=config.vpn_type.value,
                **sums,
                total_bytes=sums["total_received"] + sums["total_sent"],
                period_bytes=received + sent,
                period_received=received,
                period_sent=sent,
                first_seen_at=min((s.first_seen_at for s in found if s.first_seen_at), default=None),
                last_seen_at=max((s.last_seen_at for s in found if s.last_seen_at), default=None),
                daily=[{"date": date, "bytes": total} for date, total in sorted(daily.items())],
            )
        )
        # The same client imported on two nodes of one HA group reads the same counters.
        identity = (tuple(scope), config.client_name, config.vpn_type.value)
        if identity in counted:
            continue
        counted.add(identity)
        totals.received += sums["total_received"]
        totals.sent += sums["total_sent"]
        totals.received_vpn += sums["total_received_vpn"]
        totals.sent_vpn += sums["total_sent_vpn"]
        totals.received_antizapret += sums["total_received_antizapret"]
        totals.sent_antizapret += sums["total_sent_antizapret"]
        totals.sessions += sums["total_sessions"]
        totals.period_received += received
        totals.period_sent += sent
    totals.bytes = totals.received + totals.sent
    totals.period_bytes = totals.period_received + totals.period_sent
    return rows, totals
