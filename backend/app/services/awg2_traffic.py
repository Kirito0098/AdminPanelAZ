"""AWG 2.0 traffic for one node, without HA aggregation or calls to the VPN agent."""
from datetime import datetime, timedelta

from sqlalchemy import Integer, func, true
from sqlalchemy.orm import Session

from app.models import TrafficSessionState, UserTrafficSample
from app.services.protocols import protocol_from_profile


def hourly_traffic(db: Session, node_id: int, now: datetime | None = None) -> dict:
    now = (now or datetime.utcnow()).replace(microsecond=0)
    start = now - timedelta(hours=24)
    result = {
        network: {"received": [0] * 24, "sent": [0] * 24, "online": 0}
        for network in ("vpn", "antizapret")
    }
    sample = UserTrafficSample
    bucket = func.cast((func.strftime("%s", sample.created_at) - func.strftime("%s", start)) / 3600, Integer)
    totals = (
        db.query(sample.network_type, bucket, func.sum(sample.delta_received), func.sum(sample.delta_sent))
        .filter(
            sample.node_id == node_id,
            sample.protocol_type == "amneziawg2",
            sample.created_at >= start,
            sample.created_at < now,
        )
        .group_by(sample.network_type, bucket)
    )
    for network, hour, received, sent in totals:
        if network in result and 0 <= hour < 24:
            result[network]["received"][hour] = received
            result[network]["sent"][hour] = sent

    sessions = (
        db.query(TrafficSessionState.profile, TrafficSessionState.common_name)
        .filter(TrafficSessionState.node_id == node_id, TrafficSessionState.is_active == true())
        .distinct()
    )
    online = {"vpn": set(), "antizapret": set()}
    for profile, name in sessions:
        if protocol_from_profile(profile) == "amneziawg2":
            online["antizapret" if profile.startswith("antizapret") else "vpn"].add(name)
    for network, names in online.items():
        result[network]["online"] = len(names)
    return {"node_id": node_id, "start": start.isoformat() + "Z", **result}
