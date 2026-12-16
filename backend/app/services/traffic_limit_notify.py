"""Telegram notifications for automatic traffic-limit blocks and unblocks."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    TrafficLimitNotifyState,
    WgAccessPolicy,
)
from app.services.access_policy import AccessPolicyService, is_node_default_policy_client
from app.services.protocols import normalize_protocol
from app.services.admin_notify import admin_notify_service
from app.services.traffic_limit import (
    TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED,
    get_traffic_limit_period_start,
)

logger = logging.getLogger(__name__)

_POLICY_MODELS = (
    ("openvpn", OpenVpnAccessPolicy),
    ("wg", WgAccessPolicy),
    ("awg2", AmneziaWg2AccessPolicy),
)
_PROTOCOL_STATE_KEYS = {
    "openvpn": "openvpn",
    "wg": "wireguard",
    "awg2": "amneziawg2",
}


def _state_client_name(protocol_scope: str, client_name: str | None) -> str:
    name = (client_name or "").strip()
    # OpenVPN policy names are case-sensitive; WireGuard and AWG2 rows are stored lowercased.
    return name if protocol_scope == "openvpn" else name.lower()


class TrafficLimitNotifyService:
    def __init__(self, *, admin_notify=None, logger_instance: logging.Logger | None = None):
        self.admin_notify_service = admin_notify or admin_notify_service
        self.logger = logger_instance or logger

    def process_node(
        self,
        db: Session,
        node: Node,
        access_svc: AccessPolicyService,
    ) -> None:
        """Failures stay per-node; per-node alerts are intentional for HA replicas."""
        node_id = node.id
        limited: set[tuple[str, str]] = set()
        ordered_entries: list[tuple[str, object, str]] = []
        client_names: list[str] = []
        seen_names: set[str] = set()
        for protocol_scope, model in _POLICY_MODELS:
            rows = (
                db.query(model)
                .filter_by(node_id=node_id)
                .filter(model.traffic_limit_bytes.isnot(None))
                .all()
            )
            for row in rows:
                if is_node_default_policy_client(row.client_name):
                    continue
                name = _state_client_name(protocol_scope, row.client_name)
                if not name:
                    continue
                limited.add((protocol_scope, name))
                ordered_entries.append((protocol_scope, row, name))
                if row.client_name not in seen_names:
                    seen_names.add(row.client_name)
                    client_names.append(row.client_name)

        states_by_key = {
            (row.protocol, row.client_name): row
            for row in db.query(TrafficLimitNotifyState).filter_by(node_id=node_id).all()
        }
        policies = access_svc.get_all_policies(client_names) if client_names else {}
        notifications: list[tuple[str, Node, str, str, dict]] = []
        stale: list[TrafficLimitNotifyState] = []
        for protocol_scope, policy_row, name in ordered_entries:
            state = policies.get(policy_row.client_name, {}).get(
                _PROTOCOL_STATE_KEYS[protocol_scope], {}
            )
            row = states_by_key.get((protocol_scope, name))
            if not state.get("traffic_limit_bytes"):
                if row is not None:
                    db.delete(row)
                continue
            if row is None:
                row = TrafficLimitNotifyState(
                    node_id=node_id, protocol=protocol_scope, client_name=name
                )
                db.add(row)
                states_by_key[(protocol_scope, name)] = row
            self._apply_transition(
                node=node,
                protocol_scope=protocol_scope,
                client_name=name,
                row=row,
                state=state,
                notifications=notifications,
            )
        for key, row in states_by_key.items():
            if key not in limited:
                stale.append(row)
        for row in stale:
            db.delete(row)
        if db.new or db.dirty or db.deleted:
            db.commit()
        self._dispatch_notifications(db, notifications)

    def process_client(
        self,
        db: Session,
        *,
        node: Node,
        protocol_scope: str,
        client_name: str,
        access_svc: AccessPolicyService,
    ) -> None:
        name = _state_client_name(protocol_scope, client_name)
        if not name:
            return

        if protocol_scope == "openvpn":
            state = access_svc.get_openvpn_policy(name)
        elif protocol_scope == "wg":
            state = access_svc.get_wg_policy(name)
        elif protocol_scope == "awg2":
            state = access_svc.get_awg2_policy(name)
        else:
            return

        row = (
            db.query(TrafficLimitNotifyState)
            .filter_by(node_id=node.id, protocol=protocol_scope, client_name=name)
            .first()
        )
        if not state.get("traffic_limit_bytes"):
            if row is not None:
                db.delete(row)
                db.commit()
            return
        if row is None:
            row = TrafficLimitNotifyState(node_id=node.id, protocol=protocol_scope, client_name=name)
            db.add(row)
        notifications: list[tuple[str, Node, str, str, dict]] = []
        self._apply_transition(
            node=node,
            protocol_scope=protocol_scope,
            client_name=name,
            row=row,
            state=state,
            notifications=notifications,
        )
        db.commit()
        self._dispatch_notifications(db, notifications)

    def _apply_transition(
        self,
        *,
        node: Node,
        protocol_scope: str,
        client_name: str,
        row: TrafficLimitNotifyState,
        state: dict,
        notifications: list[tuple[str, Node, str, str, dict]],
    ) -> None:
        period_days = state.get("traffic_limit_period_days")
        period_start = self._period_start_key(period_days)
        traffic_blocked = bool(
            state.get("traffic_limit_exceeded") and state.get("block_mode") == "traffic_limit"
        )
        prev_blocked = bool(row.traffic_blocked)
        target_type = normalize_protocol(protocol_scope)
        if not prev_blocked and traffic_blocked:
            notifications.append(("block", node, target_type, client_name, state))
            row.notified_block_period = period_start
        elif prev_blocked and not traffic_blocked:
            notifications.append(("unblock", node, target_type, client_name, state))
            row.notified_unblock_period = period_start
            row.notified_block_period = None
        row.traffic_blocked = traffic_blocked
        row.last_period_start = period_start

    def _dispatch_notifications(
        self,
        db: Session,
        notifications: list[tuple[str, Node, str, str, dict]],
    ) -> None:
        for kind, node, target_type, client_name, state in notifications:
            try:
                if kind == "block":
                    self._send_block_notification(
                        db, node=node, target_type=target_type, client_name=client_name, state=state
                    )
                else:
                    self._send_unblock_notification(
                        db, node=node, target_type=target_type, client_name=client_name, state=state
                    )
            except Exception as exc:  # noqa: BLE001 - one alert failure must not stop other clients
                self.logger.warning(
                    "Traffic limit notify error for node=%s %s/%s: %s",
                    node.id,
                    target_type,
                    client_name,
                    exc,
                )

    def _drop_stale_states(self, db: Session, node_id: int, limited: set[tuple[str, str]]) -> None:
        stale = [
            row
            for row in db.query(TrafficLimitNotifyState).filter_by(node_id=node_id).all()
            if (row.protocol, row.client_name) not in limited
        ]
        for row in stale:
            db.delete(row)
        if stale:
            db.commit()

    def _period_start_key(self, period_days) -> str:
        if period_days in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
            period_start = get_traffic_limit_period_start(period_days)
            if period_start is not None:
                return period_start.isoformat()
        return "all-time"

    def _build_details(self, state: dict) -> str:
        parts = [
            f"limit_bytes={int(state.get('traffic_limit_bytes') or 0)}",
            f"consumed_bytes={int(state.get('traffic_consumed_bytes') or 0)}",
        ]
        period_days = state.get("traffic_limit_period_days")
        if period_days is not None:
            parts.append(f"period_days={period_days}")
        unblock_at = (state.get("traffic_limit_unblock_at") or "").strip()
        if unblock_at:
            parts.append(f"unblock_at={unblock_at}")
        return " ".join(parts)

    def _send_block_notification(
        self,
        db: Session,
        *,
        node: Node,
        target_type: str,
        client_name: str,
        state: dict,
    ) -> None:
        self.admin_notify_service.send_traffic_limit_block(
            db,
            target_name=client_name,
            target_type=target_type,
            details=self._build_details(state),
            node_id=node.id,
            node_name=node.name,
        )

    def _send_unblock_notification(
        self,
        db: Session,
        *,
        node: Node,
        target_type: str,
        client_name: str,
        state: dict,
    ) -> None:
        self.admin_notify_service.send_traffic_limit_unblock(
            db,
            target_name=client_name,
            target_type=target_type,
            details=self._build_details(state),
            node_id=node.id,
            node_name=node.name,
        )


traffic_limit_notify_service = TrafficLimitNotifyService()
