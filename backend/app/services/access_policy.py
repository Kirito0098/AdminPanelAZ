"""Client block/expiry policies for OpenVPN and WireGuard (ported from AdminAntizapret 1.9.0)."""

import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    OpenVpnBufferGuardEvent,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services.awg2_runtime import (
    block_client_runtime as awg2_block_client_runtime,
    block_clients_runtime as awg2_block_clients_runtime,
    unblock_client_runtime as awg2_unblock_client_runtime,
)
from app.services.node_adapter import NodeAdapter
from app.services.node_manager import get_adapter_for_node, node_metadata_dict
from app.services.openvpn_ban_hook import ensure_openvpn_ban_check
from app.services.openvpn_group import (
    OPENVPN_PROTOCOL_ALL,
    OPENVPN_PROTOCOL_TCP,
    OPENVPN_PROTOCOL_UDP,
    WIREGUARD_PROTOCOL,
)
from app.services.shared_helpers import as_utc
from app.services.traffic_limit import (
    AMNEZIAWG2_PROTOCOL,
    TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED,
    TrafficLimitExceededError,
    get_client_consumed_traffic_bytes,
    get_client_traffic_by_protocol,
    human_bytes,
    resolve_traffic_limit_state,
)
from app.services.wg_runtime import (
    block_client_runtime,
    unblock_client_runtime,
)
from app.services.wg_runtime import block_clients_runtime as wg_block_clients_runtime

logger = logging.getLogger(__name__)

NODE_DEFAULT_POLICY_CLIENT = "__node_default__"

# Sticky user-level block reasons that reconcile_* must never rewrite to manual_permanent.
USER_LEVEL_BLOCK_REASONS = frozenset({"user_suspended", "user_traffic_limit"})


# Transient "cooldown" bans for the OpenVPN disconnect-kick feature: keep a
# client banned for a few seconds so its client auto-reconnect is rejected (the
# VPN app shows an error) instead of silently re-establishing the tunnel. This
# is intentionally in-memory only (single panel process) and does not touch the
# persistent block policy in the DB.
_cooldown_bans: dict[tuple[int | None, str], float] = {}


def register_cooldown_ban(node_id: int | None, client_name: str, seconds: float) -> None:
    _cooldown_bans[(node_id, client_name)] = time.monotonic() + max(0.0, float(seconds))


def clear_cooldown_ban(node_id: int | None, client_name: str) -> None:
    _cooldown_bans.pop((node_id, client_name), None)


def is_cooldown_ban_active(node_id: int | None, client_name: str) -> bool:
    expiry = _cooldown_bans.get((node_id, client_name))
    if expiry is None:
        return False
    if time.monotonic() >= expiry:
        _cooldown_bans.pop((node_id, client_name), None)
        return False
    return True


def is_node_default_policy_client(client_name: str | None) -> bool:
    return (client_name or "").strip().lower() == NODE_DEFAULT_POLICY_CLIENT


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    # Aware datetimes stay as-is here (all stored values are naive UTC).
    return as_utc(dt, convert_aware=False)


def _policy_access_until(row) -> datetime | None:
    value = getattr(row, "access_until", None)
    if value is None:
        value = getattr(row, "expires_at", None)
    return _as_utc(value)


def _policy_access_expired(row, now: datetime | None = None) -> bool:
    current = _as_utc(now) or _now()
    access_until = _policy_access_until(row)
    return bool(access_until and access_until <= current)


def _sticky_reason(row) -> str | None:
    """Return the sticky user-level block reason on a permanent policy row, else None.

    Sticky reasons (user_suspended / user_traffic_limit) survive reconcile_* and are never
    rewritten to manual_permanent / access_expired / traffic_limit.
    """
    reason = (getattr(row, "block_reason", None) or "").strip()
    if getattr(row, "is_permanent_blocked", False) and reason in USER_LEVEL_BLOCK_REASONS:
        return reason
    return None


def delete_client_access_policies(db: Session, config: VpnConfig) -> int:
    """Delete the access policy row of a client being removed; returns the number of deleted rows.

    WireGuard and AmneziaWG2 policies are keyed by the lower-cased name, so a row still used by
    another config of the same type on the node is kept.
    """
    if config.vpn_type == VpnType.openvpn:
        model = OpenVpnAccessPolicy
        policy_name = config.client_name
        same_name = VpnConfig.client_name == config.client_name
    else:
        model = AmneziaWg2AccessPolicy if config.vpn_type == VpnType.amneziawg2 else WgAccessPolicy
        policy_name = config.client_name.strip().lower()
        same_name = func.lower(VpnConfig.client_name) == policy_name
    still_used = (
        db.query(VpnConfig.id)
        .filter(
            VpnConfig.node_id == config.node_id,
            VpnConfig.vpn_type == config.vpn_type,
            VpnConfig.id != config.id,
            same_name,
        )
        .first()
    )
    if still_used is not None:
        return 0
    return (
        db.query(model)
        .filter(model.node_id == config.node_id, model.client_name == policy_name)
        .delete(synchronize_session=False)
    )


def forget_deleted_openvpn_client(db: Session, adapter: NodeAdapter, *, node_id: int, client_name: str) -> None:
    """Remove a deleted OpenVPN client from the node's banned_clients so a new client with that name can connect.

    The client is already gone on the node, so a node error is logged instead of failing the deletion.
    """
    clear_cooldown_ban(node_id, client_name)
    svc = AccessPolicyService(db, antizapret_path=get_settings().antizapret_path, node_id=node_id, adapter=adapter)
    try:
        banned = svc.read_banned_clients()
        if client_name not in banned:
            return
        banned.discard(client_name)
        svc.write_banned_clients(banned)
    except Exception:
        logger.warning(
            "Failed to remove deleted OpenVPN client %s from banned_clients on node %s",
            client_name,
            node_id,
            exc_info=True,
        )


class AccessPolicyService:
    def __init__(
        self,
        db: Session,
        *,
        antizapret_path,
        node_id: int | None = None,
        node_name: str | None = None,
        adapter: NodeAdapter | None = None,
    ):
        self.db = db
        self.node_id = node_id
        self.node_name = node_name
        self._adapter = adapter
        self.banned_clients_file = antizapret_path / "config" / "banned_clients"
        self.wg_runtime_calls = 0

    def _require_node_id(self) -> int:
        if self.node_id is None:
            raise ValueError("node_id is required for access policy DB operations")
        return self.node_id

    def _attach_node_context(self, payload: dict) -> dict:
        if self.node_id is None:
            return payload
        return {
            **payload,
            "node_id": self.node_id,
            "node_name": self.node_name,
        }

    def _consumed_bytes(
        self,
        client_name: str,
        *,
        period_days: int | None = None,
        protocol_types: set[str] | frozenset[str] | None = None,
    ) -> int:
        return get_client_consumed_traffic_bytes(
            self.db,
            client_name=client_name,
            node_id=self.node_id,
            period_days=period_days,
            protocol_types=protocol_types,
            normalize_identity=lambda name: (name or "").strip().lower(),
        )

    def _ovpn_traffic_state(self, row: OpenVpnAccessPolicy | None, *, client_name: str | None = None) -> dict:
        if row is None:
            name = (client_name or "").strip()
            period_days = None
            limit_bytes = None
        else:
            name = row.client_name
            period_days = row.traffic_limit_period_days
            limit_bytes = row.traffic_limit_bytes

        consumed = self._consumed_bytes(name, period_days=period_days, protocol_types=OPENVPN_PROTOCOL_ALL) if name else 0
        state = resolve_traffic_limit_state(
            traffic_limit_bytes=limit_bytes,
            traffic_limit_period_days=period_days,
            consumed_bytes=consumed,
        )
        if name:
            state["traffic_consumed_udp_bytes"] = self._consumed_bytes(
                name, period_days=period_days, protocol_types={OPENVPN_PROTOCOL_UDP}
            )
            state["traffic_consumed_tcp_bytes"] = self._consumed_bytes(
                name, period_days=period_days, protocol_types={OPENVPN_PROTOCOL_TCP}
            )
        else:
            state["traffic_consumed_udp_bytes"] = 0
            state["traffic_consumed_tcp_bytes"] = 0
        return state

    def _wg_traffic_state(self, row: WgAccessPolicy | None, *, client_name: str | None = None) -> dict:
        if row is None:
            name = (client_name or "").strip().lower()
            consumed = (
                self._consumed_bytes(name, period_days=None, protocol_types=WIREGUARD_PROTOCOL) if name else 0
            )
            return resolve_traffic_limit_state(
                traffic_limit_bytes=None,
                traffic_limit_period_days=None,
                consumed_bytes=consumed,
            )
        consumed = self._consumed_bytes(
            row.client_name,
            period_days=row.traffic_limit_period_days,
            protocol_types=WIREGUARD_PROTOCOL,
        )
        return resolve_traffic_limit_state(
            traffic_limit_bytes=row.traffic_limit_bytes,
            traffic_limit_period_days=row.traffic_limit_period_days,
            consumed_bytes=consumed,
        )

    def _traffic_human_fields(self, traffic_state: dict) -> dict:
        fields = {
            **traffic_state,
            "traffic_consumed_human": human_bytes(traffic_state.get("traffic_consumed_bytes")),
            "traffic_bytes_left_human": human_bytes(traffic_state.get("traffic_bytes_left")),
        }
        if "traffic_consumed_udp_bytes" in traffic_state:
            fields["traffic_consumed_udp_human"] = human_bytes(traffic_state.get("traffic_consumed_udp_bytes"))
        if "traffic_consumed_tcp_bytes" in traffic_state:
            fields["traffic_consumed_tcp_human"] = human_bytes(traffic_state.get("traffic_consumed_tcp_bytes"))
        return fields

    def _traffic_display_fields(
        self,
        by_protocol: dict[str, int],
        protocols: frozenset[str],
        period_days: int | None,
    ) -> dict:
        """Traffic for the card's display window (separate from limit accounting)."""
        udp = int(by_protocol.get(OPENVPN_PROTOCOL_UDP, 0))
        tcp = int(by_protocol.get(OPENVPN_PROTOCOL_TCP, 0))
        total = sum(int(by_protocol.get(protocol, 0)) for protocol in protocols)
        return {
            "traffic_display_period_days": period_days,
            "traffic_display_bytes": total,
            "traffic_display_human": human_bytes(total),
            "traffic_display_udp_bytes": udp,
            "traffic_display_udp_human": human_bytes(udp),
            "traffic_display_tcp_bytes": tcp,
            "traffic_display_tcp_human": human_bytes(tcp),
        }

    def read_banned_clients(self) -> set[str]:
        if self._adapter is not None:
            content = self._adapter.read_config_file("banned_clients")
            banned: set[str] = set()
            for line in content.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    banned.add(line)
            return banned
        if not self.banned_clients_file.exists():
            return set()
        banned: set[str] = set()
        for line in self.banned_clients_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                banned.add(line)
        return banned

    def write_banned_clients(self, clients: set[str]) -> None:
        ordered = sorted(clients, key=str.lower)
        content = "\n".join(ordered) + ("\n" if ordered else "")
        if self._adapter is not None:
            self._adapter.write_config_file("banned_clients", content)
            self._adapter.ensure_openvpn_ban_check()
            return
        self.banned_clients_file.parent.mkdir(parents=True, exist_ok=True)
        self.banned_clients_file.write_text(content, encoding="utf-8")
        ensure_openvpn_ban_check(self.banned_clients_file.parent.parent)

    # ── OpenVPN ──────────────────────────────────────────────────────────

    def _get_ovpn(self, client_name: str) -> OpenVpnAccessPolicy:
        node_id = self._require_node_id()
        row = (
            self.db.query(OpenVpnAccessPolicy)
            .filter_by(node_id=node_id, client_name=client_name)
            .first()
        )
        if row is None:
            row = OpenVpnAccessPolicy(node_id=node_id, client_name=client_name)
            self.db.add(row)
            self.db.flush()
        return row

    def _ovpn_target_reason(self, state: dict, row=None) -> str | None:
        """Target block_reason: sticky user-level reasons win over computed block_mode."""
        sticky = _sticky_reason(row) if row is not None else None
        if sticky:
            return sticky
        if not state["is_blocked"]:
            return None
        mode = state["block_mode"]
        if mode == "permanent":
            return "manual_permanent"
        if mode == "access_expired":
            return "access_expired"
        if mode == "temp":
            return "manual_temp"
        if mode == "traffic_limit":
            return "traffic_limit"
        return None

    def _ovpn_state(self, row: OpenVpnAccessPolicy, now: datetime | None = None) -> dict:
        now = _as_utc(now) or _now()
        access_until = _as_utc(row.access_until)
        access_expired = bool(access_until and access_until <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._ovpn_traffic_state(row)
        traffic_exceeded = bool(traffic_state.get("traffic_limit_exceeded"))
        blocked = access_expired or temp or perm or traffic_exceeded
        # Permanent admin ban outranks schedule expiry for block_mode / block_reason.
        if perm:
            block_mode = "permanent"
        elif access_expired:
            block_mode = "access_expired"
        elif temp:
            block_mode = "temp"
        elif traffic_exceeded:
            block_mode = "traffic_limit"
        else:
            block_mode = "none"
        return self._attach_node_context({
            "is_blocked": blocked,
            "block_mode": block_mode,
            "access_expired": access_expired,
            "access_until": access_until.isoformat() if access_until else None,
            "blocked_days_left": (block_until - now).days if temp and block_until else None,
            "block_duration_days": row.block_days,
            "block_until": block_until.strftime("%Y-%m-%d %H:%M:%S") if block_until else None,
            "traffic_limit_exceeded": traffic_exceeded,
            **self._traffic_human_fields(traffic_state),
        })

    def _cleanup_ovpn_temp_block(self, row: OpenVpnAccessPolicy, now: datetime) -> bool:
        if row.is_temp_blocked and row.block_until and _as_utc(row.block_until) <= now:
            row.is_temp_blocked = False
            row.block_until = None
            row.block_days = None
            if row.block_reason == "manual_temp":
                row.block_reason = None
            row.block_started_at = None
            return True
        return False

    def _cleanup_ovpn_traffic_limit(self, row: OpenVpnAccessPolicy, traffic_state: dict, *, traffic_limit_changed: bool = False) -> bool:
        traffic_exceeded = bool(traffic_state.get("traffic_limit_exceeded"))
        changed = False
        if traffic_exceeded:
            if (
                row.is_permanent_blocked
                and not row.is_temp_blocked
                and not (row.updated_by or "").strip()
                and not _sticky_reason(row)
            ):
                row.is_permanent_blocked = False
                row.block_started_at = None
                row.block_days = None
                row.block_until = None
                changed = True
            return changed
        if row.block_reason == "traffic_limit":
            row.block_started_at = None
            row.block_days = None
            row.block_until = None
            changed = True
        if (
            traffic_limit_changed
            and not traffic_exceeded
            and row.is_permanent_blocked
            and not row.is_temp_blocked
            and (row.block_reason or "") == "traffic_limit"
        ):
            row.is_permanent_blocked = False
            row.block_started_at = None
            row.block_days = None
            row.block_until = None
            changed = True
        return changed

    def _openvpn_runtime_ban_active(self, node_id: int, client_name: str) -> bool:
        """Bans outside the policy row: the disconnect cooldown and a Buffer Guard temporary ban."""
        if is_cooldown_ban_active(node_id, client_name):
            return True
        guard_ban = (
            self.db.query(OpenVpnBufferGuardEvent.id)
            .filter(
                OpenVpnBufferGuardEvent.node_id == node_id,
                OpenVpnBufferGuardEvent.common_name == client_name,
                OpenVpnBufferGuardEvent.ban_expires_at > _now(),
            )
            .first()
        )
        return guard_ban is not None

    def reconcile_openvpn(self, client_name: str, *, traffic_limit_changed: bool = False) -> None:
        node_id = self._require_node_id()
        row = (
            self.db.query(OpenVpnAccessPolicy)
            .filter_by(node_id=node_id, client_name=client_name)
            .first()
        )
        banned = self.read_banned_clients()
        if row is None:
            want_ban = self._openvpn_runtime_ban_active(node_id, client_name)
            has_ban = client_name in banned
            if want_ban and not has_ban:
                banned.add(client_name)
                self.write_banned_clients(banned)
            elif not want_ban and has_ban:
                banned.discard(client_name)
                self.write_banned_clients(banned)
            return
        now = _now()
        self._cleanup_ovpn_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            row.block_reason = None
        traffic_state = self._ovpn_traffic_state(row)
        self._cleanup_ovpn_traffic_limit(row, traffic_state, traffic_limit_changed=traffic_limit_changed)
        state = self._ovpn_state(row, now)
        target_reason = self._ovpn_target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        if state["is_blocked"]:
            banned.add(client_name)
        else:
            banned.discard(client_name)
        if self._openvpn_runtime_ban_active(node_id, client_name):
            banned.add(client_name)
        # Коммит до сетевых вызовов: write_banned_clients() ходит на узел, и открытая
        # транзакция записи SQLite всё это время блокирует остальных писателей панели.
        self.db.commit()
        self.write_banned_clients(banned)

    def openvpn_temp_block(self, client_name: str, days: int, *, actor: str | None = None) -> dict:
        row = self._get_ovpn(client_name)
        now = _now()
        row.is_temp_blocked = True
        row.is_permanent_blocked = False
        row.block_reason = "manual_temp"
        row.block_started_at = now
        row.block_days = days
        row.block_until = now + timedelta(days=days)
        row.updated_by = actor
        self.db.commit()
        self.reconcile_openvpn(client_name)
        return self._ovpn_state(row)

    def openvpn_temp_block_minutes(self, client_name: str, minutes: int, *, actor: str | None = None) -> dict:
        """Short temporary block (minutes): «disconnect device + block for N minutes»."""
        window = int(minutes)
        if window <= 0:
            raise ValueError("minutes must be positive")
        row = self._get_ovpn(client_name)
        now = _now()
        row.is_temp_blocked = True
        row.is_permanent_blocked = False
        row.block_reason = "manual_temp"
        row.block_started_at = now
        row.block_days = None
        row.block_until = now + timedelta(minutes=window)
        row.updated_by = actor
        self.db.commit()
        self.reconcile_openvpn(client_name)
        return self._ovpn_state(row)

    def openvpn_permanent_block(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_ovpn(client_name)
        now = _now()
        row.is_temp_blocked = False
        row.is_permanent_blocked = True
        row.block_reason = "manual_permanent"
        row.block_started_at = now
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_openvpn(client_name)
        return self._ovpn_state(row)

    def openvpn_unblock(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_ovpn(client_name)
        traffic_state = self._ovpn_traffic_state(row)
        if traffic_state.get("traffic_limit_exceeded"):
            raise TrafficLimitExceededError()
        still_access_expired = _policy_access_expired(row)
        row.is_temp_blocked = False
        row.is_permanent_blocked = False
        row.block_reason = None
        row.block_started_at = None
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        if still_access_expired:
            # Temporary runtime allow; next access-expiry worker tick re-blocks if access_until still past.
            banned = self.read_banned_clients()
            banned.discard(client_name)
            self.write_banned_clients(banned)
        else:
            self.reconcile_openvpn(client_name)
        return self._ovpn_state(row)

    def _policy_row_by_protocol(self, protocol: str, client_name: str):
        if protocol == "openvpn":
            return self._get_ovpn(client_name)
        if protocol == "wireguard":
            return self._get_wg(client_name)
        if protocol == "amneziawg2":
            return self._get_awg2(client_name)
        raise ValueError(f"unsupported protocol: {protocol}")

    def set_reason_block(self, protocol: str, client_name: str, reason: str, *, actor: str | None = None) -> dict:
        """Set a sticky user-level block reason (user_suspended / user_traffic_limit)."""
        if reason not in USER_LEVEL_BLOCK_REASONS:
            raise ValueError(f"unsupported reason: {reason}")
        row = self._policy_row_by_protocol(protocol, client_name)
        if row.is_permanent_blocked and (row.block_reason or "") == "manual_permanent":
            return getattr(self, f"get_{protocol}_policy")(client_name)
        now = _now()
        row.is_temp_blocked = False
        row.is_permanent_blocked = True
        row.block_reason = reason
        row.block_started_at = now
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        getattr(self, f"reconcile_{protocol}")(client_name)
        return getattr(self, f"get_{protocol}_policy")(client_name)

    def lift_reason_block(self, protocol: str, client_name: str, reason: str, *, actor: str | None = None) -> dict:
        """Lift only the matching sticky reason; no-op when the row carries another reason."""
        row = self._policy_row_by_protocol(protocol, client_name)
        if (row.block_reason or "") != reason:
            return getattr(self, f"get_{protocol}_policy")(client_name)
        row.is_permanent_blocked = False
        row.block_reason = None
        row.block_started_at = None
        row.updated_by = actor
        self.db.commit()
        getattr(self, f"reconcile_{protocol}")(client_name)
        return getattr(self, f"get_{protocol}_policy")(client_name)

    def openvpn_set_traffic_limit(
        self,
        client_name: str,
        limit_bytes: int,
        *,
        period_days: int | None = None,
        actor: str | None = None,
    ) -> dict:
        if int(limit_bytes) < 1:
            raise ValueError("Лимит трафика должен быть не меньше 1 байта")
        row = self._get_ovpn(client_name)
        row.traffic_limit_bytes = int(limit_bytes)
        if period_days is not None:
            if int(period_days) not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
                raise ValueError("Период лимита трафика должен быть 1, 7 или 30 дней.")
            row.traffic_limit_period_days = int(period_days)
        else:
            row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_openvpn(client_name, traffic_limit_changed=True)
        return self._ovpn_state(row)

    def openvpn_clear_traffic_limit(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_ovpn(client_name)
        row.traffic_limit_bytes = None
        row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_openvpn(client_name, traffic_limit_changed=True)
        return self._ovpn_state(row)

    def get_openvpn_policy(self, client_name: str) -> dict:
        node_id = self._require_node_id()
        row = (
            self.db.query(OpenVpnAccessPolicy)
            .filter_by(node_id=node_id, client_name=client_name)
            .first()
        )
        if row is None:
            traffic_state = self._ovpn_traffic_state(None, client_name=client_name)
            return self._attach_node_context({
                "is_blocked": client_name in self.read_banned_clients(),
                "block_mode": "none",
                "access_until": None,
                **self._traffic_human_fields(traffic_state),
            })
        return self._ovpn_state(row)

    # ── WireGuard ────────────────────────────────────────────────────────

    def _get_wg(self, client_name: str) -> WgAccessPolicy:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(WgAccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            row = WgAccessPolicy(node_id=node_id, client_name=normalized)
            self.db.add(row)
            self.db.flush()
        return row

    def _wg_target_reason(self, state: dict, row=None) -> str | None:
        sticky = _sticky_reason(row) if row is not None else None
        if sticky:
            return sticky
        if not state["is_blocked"]:
            return None
        mode = state["block_mode"]
        if mode == "access_expired":
            return "access_expired"
        if mode == "permanent":
            return "manual_permanent"
        if mode == "temp":
            return "manual_temp"
        if mode == "traffic_limit":
            return "traffic_limit"
        return None

    def _cleanup_wg_temp_block(self, row: WgAccessPolicy, now: datetime) -> bool:
        if row.is_temp_blocked and row.block_until and _as_utc(row.block_until) <= now:
            row.is_temp_blocked = False
            row.block_until = None
            row.block_days = None
            if row.block_reason == "manual_temp":
                row.block_reason = None
            row.block_started_at = None
            return True
        return False

    # ── AmneziaWG2 ───────────────────────────────────────────────────────

    def _get_awg2(self, client_name: str) -> AmneziaWg2AccessPolicy:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(AmneziaWg2AccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            row = AmneziaWg2AccessPolicy(node_id=node_id, client_name=normalized)
            self.db.add(row)
            self.db.flush()
        return row

    def _cleanup_awg2_temp_block(self, row: AmneziaWg2AccessPolicy, now: datetime) -> bool:
        if row.is_temp_blocked and row.block_until and _as_utc(row.block_until) <= now:
            row.is_temp_blocked = False
            row.block_until = None
            row.block_days = None
            if row.block_reason == "manual_temp":
                row.block_reason = None
            row.block_started_at = None
            return True
        return False

    def _apply_awg2_client_runtime(self, client_name: str, *, is_blocked: bool) -> dict | None:
        normalized = client_name.strip().lower()
        if self._adapter is not None:
            method_name = "block_awg2_client_runtime" if is_blocked else "unblock_awg2_client_runtime"
            method = getattr(self._adapter, method_name, None)
            if callable(method):
                return method(normalized)
        if is_blocked:
            return awg2_block_client_runtime(normalized)
        return awg2_unblock_client_runtime(normalized)

    def _reapply_all_blocked_awg2_runtime(self, *, exclude_client: str | None = None) -> list[dict]:
        now = _now()
        node_id = self._require_node_id()
        excluded = (exclude_client or "").strip().lower()
        blocked: list[str] = []
        for row in self.db.query(AmneziaWg2AccessPolicy).filter_by(node_id=node_id).all():
            if excluded and row.client_name == excluded:
                continue
            state = self._awg2_state(row, now)
            if not state["is_blocked"]:
                continue
            blocked.append(row.client_name)
        return self._reblock_runtime_batch(
            blocked,
            node_id=node_id,
            apply=self._apply_awg2_client_runtime,
            batch_method="block_awg2_clients_runtime",
            local_batch=awg2_block_clients_runtime,
        )

    def _reblock_runtime_batch(
        self,
        client_names: list[str],
        *,
        node_id: int,
        apply,
        batch_method: str,
        local_batch,
        count_wg_calls: bool = False,
    ) -> list[dict]:
        """Re-block peers with one runtime call; agents without the batch route get one call per client."""
        if not client_names:
            return []
        if self._adapter is None:
            batch = local_batch
        else:
            batch = getattr(self._adapter, batch_method, None)
            if not callable(batch):
                return [self._reblock_runtime(apply, name, node_id) for name in client_names]
        if count_wg_calls:
            self.wg_runtime_calls += 1
        try:
            results = batch([name.strip().lower() for name in client_names])
        except HTTPException as exc:
            if exc.status_code in (404, 405):
                return [self._reblock_runtime(apply, name, node_id) for name in client_names]
            error = str(exc.detail)
        except Exception as exc:
            error = str(exc)
        else:
            results = results or {}
            return [{"client_name": name, "result": results.get(name.strip().lower())} for name in client_names]
        logger.warning("Runtime re-block of %d clients on node %s failed: %s", len(client_names), node_id, error)
        return [{"client_name": name, "error": error} for name in client_names]

    @staticmethod
    def _reblock_runtime(apply, client_name: str, node_id: int) -> dict:
        """Block one peer; a failure must not leave the remaining blocked peers live."""
        try:
            return {"client_name": client_name, "result": apply(client_name, is_blocked=True)}
        except Exception as exc:
            logger.warning("Runtime re-block of %s on node %s failed: %s", client_name, node_id, exc)
            return {"client_name": client_name, "error": str(exc)}

    def _awg2_traffic_state(self, row: AmneziaWg2AccessPolicy | None, *, client_name: str | None = None) -> dict:
        if row is None:
            name = (client_name or "").strip().lower()
            consumed = (
                self._consumed_bytes(name, period_days=None, protocol_types=AMNEZIAWG2_PROTOCOL) if name else 0
            )
            return resolve_traffic_limit_state(
                traffic_limit_bytes=None,
                traffic_limit_period_days=None,
                consumed_bytes=consumed,
            )
        consumed = self._consumed_bytes(
            row.client_name,
            period_days=row.traffic_limit_period_days,
            protocol_types=AMNEZIAWG2_PROTOCOL,
        )
        return resolve_traffic_limit_state(
            traffic_limit_bytes=row.traffic_limit_bytes,
            traffic_limit_period_days=row.traffic_limit_period_days,
            consumed_bytes=consumed,
        )

    def _awg2_target_reason(self, state: dict, row=None) -> str | None:
        sticky = _sticky_reason(row) if row is not None else None
        if sticky:
            return sticky
        if not state["is_blocked"]:
            return None
        mode = state["block_mode"]
        if mode == "access_expired":
            return "access_expired"
        if mode == "permanent":
            return "manual_permanent"
        if mode == "temp":
            return "manual_temp"
        if mode == "traffic_limit":
            return "traffic_limit"
        return None

    def _awg2_state(self, row: AmneziaWg2AccessPolicy, now: datetime | None = None) -> dict:
        now = _as_utc(now) or _now()
        access_until = _as_utc(row.access_until)
        access_expired = bool(access_until and access_until <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._awg2_traffic_state(row)
        traffic_exceeded = bool(traffic_state.get("traffic_limit_exceeded"))
        blocked = access_expired or temp or perm or traffic_exceeded
        # Permanent admin ban outranks schedule expiry for block_mode / block_reason.
        if perm:
            block_mode = "permanent"
        elif access_expired:
            block_mode = "access_expired"
        elif temp:
            block_mode = "temp"
        elif traffic_exceeded:
            block_mode = "traffic_limit"
        else:
            block_mode = "none"
        return self._attach_node_context({
            "is_blocked": blocked,
            "block_mode": block_mode,
            "access_expired": access_expired,
            "access_until": access_until.isoformat() if access_until else None,
            "blocked_days_left": (block_until - now).days if temp and block_until else None,
            "block_duration_days": row.block_days,
            "block_until": block_until.strftime("%Y-%m-%d %H:%M:%S") if block_until else None,
            "traffic_limit_exceeded": traffic_exceeded,
            **self._traffic_human_fields(traffic_state),
        })

    def reconcile_awg2(
        self,
        client_name: str,
        *,
        apply_runtime: bool = True,
        force_runtime: bool = False,
        traffic_limit_changed: bool = False,
    ) -> None:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(AmneziaWg2AccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            return
        now = _now()
        before_blocked = bool(self._awg2_state(row, now)["is_blocked"])
        before_reason = row.block_reason
        self._cleanup_awg2_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            # Keep is_permanent_blocked — access schedule must not wipe a manual ban.
            row.block_reason = None
        traffic_state = self._awg2_traffic_state(row)
        sticky = _sticky_reason(row)
        # Only a permanent block owned by the traffic limit may be lifted when the limit changes;
        # manual_permanent / sticky user reasons are independent and must survive.
        limit_owned_ban = (row.block_reason or "") == "traffic_limit"
        if not sticky and row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
            row.block_reason = None
        state = self._awg2_state(row, now)
        if not sticky:
            if state["is_blocked"] and state["block_mode"] in {"traffic_limit", "access_expired"}:
                row.block_reason = state["block_mode"]
            elif row.block_reason == "traffic_limit" and not state["is_blocked"]:
                row.block_reason = None
            elif row.block_reason == "access_expired" and not state["is_blocked"]:
                row.block_reason = None
        if (
            traffic_limit_changed
            and not state["traffic_limit_exceeded"]
            and row.is_permanent_blocked
            and not row.is_temp_blocked
            and limit_owned_ban
        ):
            row.is_permanent_blocked = False
            row.block_reason = None
        state = self._awg2_state(row, now)
        target_reason = self._awg2_target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        after_blocked = bool(state["is_blocked"])
        after_reason = row.block_reason
        runtime_changed = before_blocked != after_blocked or before_reason != after_reason
        if apply_runtime and (runtime_changed or force_runtime):
            self._apply_awg2_client_runtime(normalized, is_blocked=after_blocked)
            if not after_blocked:
                self._reapply_all_blocked_awg2_runtime(exclude_client=normalized)
        self.db.commit()

    def awg2_temp_block(self, client_name: str, days: int, *, actor: str | None = None) -> dict:
        row = self._get_awg2(client_name)
        now = _now()
        row.is_temp_blocked = True
        row.is_permanent_blocked = False
        row.block_reason = "manual_temp"
        row.block_started_at = now
        row.block_days = days
        row.block_until = now + timedelta(days=days)
        row.updated_by = actor
        self.db.commit()
        self.reconcile_awg2(client_name, force_runtime=True)
        return self._awg2_state(row)

    def awg2_permanent_block(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_awg2(client_name)
        now = _now()
        row.is_temp_blocked = False
        row.is_permanent_blocked = True
        row.block_reason = "manual_permanent"
        row.block_started_at = now
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_awg2(client_name, force_runtime=True)
        return self._awg2_state(row)

    def awg2_unblock(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_awg2(client_name)
        traffic_state = self._awg2_traffic_state(row)
        if traffic_state.get("traffic_limit_exceeded"):
            raise TrafficLimitExceededError()
        still_access_expired = _policy_access_expired(row)
        row.is_temp_blocked = False
        row.is_permanent_blocked = False
        row.block_reason = None
        row.block_started_at = None
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        if still_access_expired:
            # Temporary runtime allow; access-expiry worker re-blocks on the next tick.
            self._apply_awg2_client_runtime(client_name.strip().lower(), is_blocked=False)
        else:
            self.reconcile_awg2(client_name, force_runtime=True)
        return self._awg2_state(row)

    def awg2_set_traffic_limit(
        self,
        client_name: str,
        limit_bytes: int,
        *,
        period_days: int | None = None,
        actor: str | None = None,
    ) -> dict:
        if int(limit_bytes) < 1:
            raise ValueError("Лимит трафика должен быть не меньше 1 байта")
        row = self._get_awg2(client_name)
        row.traffic_limit_bytes = int(limit_bytes)
        if period_days is not None:
            if int(period_days) not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
                raise ValueError("Период лимита трафика должен быть 1, 7 или 30 дней.")
            row.traffic_limit_period_days = int(period_days)
        else:
            row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_awg2(client_name, traffic_limit_changed=True, force_runtime=True)
        return self._awg2_state(row)

    def awg2_clear_traffic_limit(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_awg2(client_name)
        row.traffic_limit_bytes = None
        row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_awg2(client_name, traffic_limit_changed=True, force_runtime=True)
        return self._awg2_state(row)

    def get_awg2_policy(self, client_name: str) -> dict:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(AmneziaWg2AccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            traffic_state = self._awg2_traffic_state(None, client_name=normalized)
            return self._attach_node_context({
                "is_blocked": False,
                "block_mode": "none",
                "access_until": None,
                "blocked_days_left": None,
                "block_duration_days": None,
                "block_until": None,
                **self._traffic_human_fields(traffic_state),
            })
        return self._awg2_state(row)

    def _apply_wg_client_runtime(self, client_name: str, *, is_blocked: bool) -> dict | None:
        self.wg_runtime_calls += 1
        normalized = client_name.strip().lower()
        if self._adapter is not None:
            if is_blocked:
                return self._adapter.block_wireguard_client_runtime(normalized)
            return self._adapter.unblock_wireguard_client_runtime(normalized)
        if is_blocked:
            return block_client_runtime(normalized)
        return unblock_client_runtime(normalized)

    def _reapply_all_blocked_runtime(self, *, exclude_client: str | None = None) -> list[dict]:
        now = _now()
        node_id = self._require_node_id()
        excluded = (exclude_client or "").strip().lower()
        blocked: list[str] = []
        for row in self.db.query(WgAccessPolicy).filter_by(node_id=node_id).all():
            if is_node_default_policy_client(row.client_name):
                continue
            if excluded and row.client_name == excluded:
                continue
            state = self._wg_state(row, now)
            if not state["is_blocked"]:
                continue
            blocked.append(row.client_name)
        return self._reblock_runtime_batch(
            blocked,
            node_id=node_id,
            apply=self._apply_wg_client_runtime,
            batch_method="block_wireguard_clients_runtime",
            local_batch=wg_block_clients_runtime,
            count_wg_calls=True,
        )

    def _wg_state(self, row: WgAccessPolicy, now: datetime | None = None) -> dict:
        now = _as_utc(now) or _now()
        expires = _as_utc(row.expires_at)
        access_expired = bool(expires and expires <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._wg_traffic_state(row)
        traffic_exceeded = bool(traffic_state.get("traffic_limit_exceeded"))
        blocked = access_expired or temp or perm or traffic_exceeded
        # Permanent admin ban outranks schedule expiry for block_mode / block_reason.
        if perm:
            block_mode = "permanent"
        elif access_expired:
            block_mode = "access_expired"
        elif temp:
            block_mode = "temp"
        elif traffic_exceeded:
            block_mode = "traffic_limit"
        else:
            block_mode = "none"
        return self._attach_node_context({
            "is_blocked": blocked,
            "block_mode": block_mode,
            "expired": access_expired,
            "access_expired": access_expired,
            "access_until": expires.isoformat() if expires else None,
            "access_days_left": (expires - now).days if expires and expires > now else None,
            "blocked_days_left": (block_until - now).days if temp and block_until else None,
            "block_until": block_until.strftime("%Y-%m-%d %H:%M:%S") if block_until else None,
            "expires_at": expires.isoformat() if expires else None,
            "traffic_limit_exceeded": traffic_exceeded,
            **self._traffic_human_fields(traffic_state),
        })

    def reconcile_wg(
        self,
        client_name: str,
        *,
        apply_runtime: bool = True,
        force_runtime: bool = False,
        traffic_limit_changed: bool = False,
    ) -> None:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(WgAccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            return
        now = _now()
        before_blocked = bool(self._wg_state(row, now)["is_blocked"])
        before_reason = row.block_reason
        self._cleanup_wg_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            # Keep is_permanent_blocked — access schedule must not wipe a manual ban.
            row.block_reason = None
        traffic_state = self._wg_traffic_state(row)
        sticky = _sticky_reason(row)
        # Only a permanent block owned by the traffic limit may be lifted when the limit changes;
        # manual_permanent / sticky user reasons are independent and must survive.
        limit_owned_ban = (row.block_reason or "") == "traffic_limit"
        if not sticky and row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
            row.block_reason = None
        state = self._wg_state(row, now)
        if not sticky:
            if state["is_blocked"] and state["block_mode"] in {"traffic_limit", "access_expired"}:
                row.block_reason = state["block_mode"]
            elif row.block_reason == "traffic_limit" and not state["is_blocked"]:
                row.block_reason = None
            elif row.block_reason == "access_expired" and not state["is_blocked"]:
                row.block_reason = None
        if (
            traffic_limit_changed
            and not state["traffic_limit_exceeded"]
            and row.is_permanent_blocked
            and not row.is_temp_blocked
            and limit_owned_ban
        ):
            row.is_permanent_blocked = False
            row.block_reason = None
        state = self._wg_state(row, now)
        target_reason = self._wg_target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        after_blocked = bool(state["is_blocked"])
        after_reason = row.block_reason
        runtime_changed = before_blocked != after_blocked or before_reason != after_reason
        # Коммит до сетевых вызовов: применение runtime идёт на узел, и открытая
        # транзакция записи SQLite всё это время держит write-lock всей панели.
        self.db.commit()
        if apply_runtime and (runtime_changed or force_runtime):
            self._apply_wg_client_runtime(normalized, is_blocked=after_blocked)
            if not after_blocked:
                self._reapply_all_blocked_runtime(exclude_client=normalized)

    @staticmethod
    def _wg_expiry_from(existing: datetime | None, days: int, *, extend: bool) -> datetime:
        now = _now()
        base = existing if (extend and existing and existing > now) else now
        return base + timedelta(days=days)

    def wg_expiry_target(self, client_name: str, days: int, *, extend: bool = False) -> datetime:
        """Deadline that wg_set_expiry would write — for the owner conflict guard."""
        normalized = client_name.strip().lower()
        row = (
            self.db.query(WgAccessPolicy)
            .filter_by(node_id=self._require_node_id(), client_name=normalized)
            .first()
        )
        existing = _as_utc(row.expires_at) if row is not None else None
        return self._wg_expiry_from(existing, days, extend=extend)

    def wg_set_expiry(self, client_name: str, days: int, *, extend: bool = False, actor: str | None = None) -> dict:
        row = self._get_wg(client_name)
        row.expires_at = self._wg_expiry_from(_as_utc(row.expires_at), days, extend=extend)
        row.updated_by = actor
        self.db.commit()
        self.reconcile_wg(client_name, force_runtime=True)
        return self._wg_state(row)

    def wg_temp_block(self, client_name: str, days: int, *, actor: str | None = None) -> dict:
        row = self._get_wg(client_name)
        now = _now()
        row.is_temp_blocked = True
        row.is_permanent_blocked = False
        row.block_reason = "manual_temp"
        row.block_started_at = now
        row.block_days = days
        row.block_until = now + timedelta(days=days)
        row.updated_by = actor
        self.db.commit()
        self.reconcile_wg(client_name, force_runtime=True)
        return self._wg_state(row)

    def wg_permanent_block(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_wg(client_name)
        now = _now()
        row.is_temp_blocked = False
        row.is_permanent_blocked = True
        row.block_reason = "manual_permanent"
        row.block_started_at = now
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_wg(client_name, force_runtime=True)
        return self._wg_state(row)

    def wg_unblock(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_wg(client_name)
        traffic_state = self._wg_traffic_state(row)
        if traffic_state.get("traffic_limit_exceeded"):
            raise TrafficLimitExceededError()
        still_access_expired = _policy_access_expired(row)
        row.is_temp_blocked = False
        row.is_permanent_blocked = False
        row.block_reason = None
        row.block_started_at = None
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        if still_access_expired:
            # Temporary runtime allow; access-expiry worker re-blocks on the next tick.
            self._apply_wg_client_runtime(client_name.strip().lower(), is_blocked=False)
        else:
            self.reconcile_wg(client_name, force_runtime=True)
        return self._wg_state(row)

    def wg_set_traffic_limit(
        self,
        client_name: str,
        limit_bytes: int,
        *,
        period_days: int | None = None,
        actor: str | None = None,
    ) -> dict:
        if int(limit_bytes) < 1:
            raise ValueError("Лимит трафика должен быть не меньше 1 байта")
        row = self._get_wg(client_name)
        row.traffic_limit_bytes = int(limit_bytes)
        if period_days is not None:
            if int(period_days) not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
                raise ValueError("Период лимита трафика должен быть 1, 7 или 30 дней.")
            row.traffic_limit_period_days = int(period_days)
        else:
            row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_wg(client_name, traffic_limit_changed=True, force_runtime=True)
        return self._wg_state(row)

    def wg_clear_traffic_limit(self, client_name: str, *, actor: str | None = None) -> dict:
        row = self._get_wg(client_name)
        row.traffic_limit_bytes = None
        row.traffic_limit_period_days = None
        row.updated_by = actor
        self.db.commit()
        self.reconcile_wg(client_name, traffic_limit_changed=True, force_runtime=True)
        return self._wg_state(row)

    def get_wg_policy(self, client_name: str) -> dict:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(WgAccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            traffic_state = self._wg_traffic_state(None, client_name=normalized)
            return self._attach_node_context({
                "is_blocked": False,
                "block_mode": "none",
                "access_until": None,
                "expires_at": None,
                **self._traffic_human_fields(traffic_state),
            })
        return self._wg_state(row)

    def get_all_policies(
        self,
        client_names: list[str],
        *,
        traffic_display_days: int | None = None,
    ) -> dict[str, dict]:
        if traffic_display_days is not None:
            # Данные старше окна хранения уже удалены — не подписываем их как весь период.
            retention = max(1, int(get_settings().traffic_sample_retention_days or 90))
            traffic_display_days = min(int(traffic_display_days), retention)
        display_by_client = get_client_traffic_by_protocol(
            self.db,
            client_names=client_names,
            node_id=self.node_id,
            days=traffic_display_days,
            normalize_identity=lambda name: (name or "").strip().lower(),
        )
        result: dict[str, dict] = {}
        for name in client_names:
            by_protocol = display_by_client.get(name.strip().lower(), {})
            ovpn = self.get_openvpn_policy(name)
            wg = self.get_wg_policy(name)
            awg2 = self.get_awg2_policy(name)
            result[name] = {
                "openvpn": {
                    **ovpn,
                    **self._traffic_display_fields(by_protocol, OPENVPN_PROTOCOL_ALL, traffic_display_days),
                },
                "wireguard": {
                    **wg,
                    **self._traffic_display_fields(by_protocol, WIREGUARD_PROTOCOL, traffic_display_days),
                },
                "amneziawg2": {
                    **awg2,
                    **self._traffic_display_fields(by_protocol, AMNEZIAWG2_PROTOCOL, traffic_display_days),
                },
            }
        return result

    def reconcile_all_wg_policies(
        self,
        *,
        apply_runtime: bool = True,
        node_id: int | None = None,
        sync_all_runtime: bool = False,
    ) -> dict:
        target_node = node_id if node_id is not None else self.node_id
        if target_node is None:
            return {
                "wg_policy_reconcile": "skipped",
                "node_id": None,
                "blocked_clients": [],
                "unblocked_clients": [],
                "changed_clients": [],
                "clients_total": 0,
                "clients_changed": 0,
                "wg_runtime_calls": 0,
                "runtime": {"blocked": [], "unblocked": []},
            }

        now = _now()
        changed = False
        blocked_clients: list[str] = []
        unblocked_clients: list[str] = []
        changed_runtime_clients: list[tuple[str, bool]] = []

        self.wg_runtime_calls = 0
        rows = self.db.query(WgAccessPolicy).filter_by(node_id=target_node).all()
        for row in rows:
            if is_node_default_policy_client(row.client_name):
                continue
            before_blocked = bool(self._wg_state(row, now)["is_blocked"])
            before_reason = row.block_reason
            if self._cleanup_wg_temp_block(row, now):
                changed = True
            traffic_state = self._wg_traffic_state(row)
            if row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
                row.block_reason = None
                changed = True
            state = self._wg_state(row, now)
            target_reason = self._wg_target_reason(state, row=row)
            if row.block_reason != target_reason:
                row.block_reason = target_reason
                changed = True
            after_blocked = bool(state["is_blocked"])
            after_reason = row.block_reason
            if before_blocked != after_blocked or before_reason != after_reason:
                changed_runtime_clients.append((row.client_name, after_blocked))
            if after_blocked:
                blocked_clients.append(row.client_name)
            else:
                unblocked_clients.append(row.client_name)

        if changed:
            self.db.commit()

        runtime: dict[str, list] = {"blocked": [], "unblocked": []}
        runtime_targets: list[tuple[str, bool]] = []
        if apply_runtime:
            if sync_all_runtime:
                runtime_targets = [(name, False) for name in unblocked_clients]
                runtime_targets.extend((name, True) for name in blocked_clients)
            else:
                runtime_targets = list(changed_runtime_clients)

        applied_unblock = False
        for client_name, is_blocked in runtime_targets:
            result = self._apply_wg_client_runtime(client_name, is_blocked=is_blocked)
            bucket = "blocked" if is_blocked else "unblocked"
            runtime[bucket].append({"client_name": client_name, "result": result})
            if not is_blocked:
                applied_unblock = True

        if apply_runtime and applied_unblock and not sync_all_runtime:
            for item in self._reapply_all_blocked_runtime():
                runtime["blocked"].append(item)

        return {
            "wg_policy_reconcile": "ok",
            "node_id": target_node,
            "blocked_clients": blocked_clients,
            "unblocked_clients": unblocked_clients,
            "changed_clients": [name for name, _ in changed_runtime_clients],
            "clients_total": len(rows),
            "clients_changed": len(changed_runtime_clients),
            "wg_runtime_calls": self.wg_runtime_calls,
            "runtime": runtime,
        }

    def reconcile_all_awg2_policies(
        self,
        *,
        apply_runtime: bool = True,
        node_id: int | None = None,
        sync_all_runtime: bool = False,
    ) -> dict:
        """Reconcile all AmneziaWG2 policies on a node, mirroring reconcile_all_wg_policies.

        With ``sync_all_runtime=True`` (startup full sync) every AWG2 client's runtime
        block state is re-applied from the DB, so blocks survive a node/server restart or
        awg-quick re-run. Blocked clients go through the batch route
        (``block_awg2_clients_runtime`` / ``awg2_block_clients_runtime``) via
        ``_reapply_all_blocked_awg2_runtime``; AWG2 has no batch unblock, so unblocks are
        applied per client.
        """
        target_node = node_id if node_id is not None else self.node_id
        if target_node is None:
            return {
                "awg2_policy_reconcile": "skipped",
                "node_id": None,
                "blocked_clients": [],
                "unblocked_clients": [],
                "changed_clients": [],
                "clients_total": 0,
                "clients_changed": 0,
                "wg_runtime_calls": 0,
                "runtime": {"blocked": [], "unblocked": []},
            }

        now = _now()
        changed = False
        blocked_clients: list[str] = []
        unblocked_clients: list[str] = []
        changed_runtime_clients: list[tuple[str, bool]] = []

        self.wg_runtime_calls = 0
        rows = self.db.query(AmneziaWg2AccessPolicy).filter_by(node_id=target_node).all()
        for row in rows:
            before_blocked = bool(self._awg2_state(row, now)["is_blocked"])
            before_reason = row.block_reason
            if self._cleanup_awg2_temp_block(row, now):
                changed = True
            traffic_state = self._awg2_traffic_state(row)
            if row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
                row.block_reason = None
                changed = True
            state = self._awg2_state(row, now)
            target_reason = self._awg2_target_reason(state, row=row)
            if row.block_reason != target_reason:
                row.block_reason = target_reason
                changed = True
            after_blocked = bool(state["is_blocked"])
            after_reason = row.block_reason
            if before_blocked != after_blocked or before_reason != after_reason:
                changed_runtime_clients.append((row.client_name, after_blocked))
            if after_blocked:
                blocked_clients.append(row.client_name)
            else:
                unblocked_clients.append(row.client_name)

        if changed:
            self.db.commit()

        runtime: dict[str, list] = {"blocked": [], "unblocked": []}
        applied_unblock = False
        if apply_runtime:
            if sync_all_runtime:
                # Full sync: re-apply every client's runtime state. Unblocks are per-client
                # (AWG2 has no batch unblock); blocks collapse into one batch node call via
                # _reapply_all_blocked_awg2_runtime (which handles batch / per-client fallback).
                for client_name in unblocked_clients:
                    result = self._apply_awg2_client_runtime(client_name, is_blocked=False)
                    runtime["unblocked"].append({"client_name": client_name, "result": result})
                for item in self._reapply_all_blocked_awg2_runtime():
                    runtime["blocked"].append(item)
            else:
                for client_name, is_blocked in changed_runtime_clients:
                    result = self._apply_awg2_client_runtime(client_name, is_blocked=is_blocked)
                    bucket = "blocked" if is_blocked else "unblocked"
                    runtime[bucket].append({"client_name": client_name, "result": result})
                    if not is_blocked:
                        applied_unblock = True

        if apply_runtime and applied_unblock and not sync_all_runtime:
            for item in self._reapply_all_blocked_awg2_runtime():
                runtime["blocked"].append(item)

        return {
            "awg2_policy_reconcile": "ok",
            "node_id": target_node,
            "blocked_clients": blocked_clients,
            "unblocked_clients": unblocked_clients,
            "changed_clients": [name for name, _ in changed_runtime_clients],
            "clients_total": len(rows),
            "clients_changed": len(changed_runtime_clients),
            "wg_runtime_calls": self.wg_runtime_calls,
            "runtime": runtime,
        }

    def reconcile_all_traffic_limits(self, *, node_id: int | None = None) -> dict:
        target_node = node_id if node_id is not None else self.node_id
        if target_node is None:
            return {
                "traffic_limit_reconcile": "skipped",
                "changed": 0,
                "node_id": None,
                "clients_total": 0,
                "clients_changed": 0,
                "wg_runtime_calls": 0,
            }
        self.wg_runtime_calls = 0
        changed = 0
        wg_rows = self.db.query(WgAccessPolicy).filter_by(node_id=target_node).all()
        ovpn_rows = self.db.query(OpenVpnAccessPolicy).filter_by(node_id=target_node).all()
        awg2_rows = self.db.query(AmneziaWg2AccessPolicy).filter_by(node_id=target_node).all()
        for row in ovpn_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            before = row.block_reason
            self.reconcile_openvpn(row.client_name)
            after_row = (
                self.db.query(OpenVpnAccessPolicy)
                .filter_by(node_id=target_node, client_name=row.client_name)
                .first()
            )
            if after_row and after_row.block_reason != before:
                changed += 1
        for row in wg_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            before = row.block_reason
            self.reconcile_wg(row.client_name, apply_runtime=True)
            after_row = (
                self.db.query(WgAccessPolicy)
                .filter_by(node_id=target_node, client_name=row.client_name)
                .first()
            )
            if after_row and after_row.block_reason != before:
                changed += 1
        for row in awg2_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            before = row.block_reason
            self.reconcile_awg2(row.client_name, apply_runtime=True)
            after_row = (
                self.db.query(AmneziaWg2AccessPolicy)
                .filter_by(node_id=target_node, client_name=row.client_name)
                .first()
            )
            if after_row and after_row.block_reason != before:
                changed += 1
        return {
            "traffic_limit_reconcile": "ok",
            "changed": changed,
            "node_id": target_node,
            "clients_total": len(ovpn_rows) + len(wg_rows) + len(awg2_rows),
            "clients_changed": changed,
            "wg_runtime_calls": self.wg_runtime_calls,
        }


def policy_service_for_node(
    db: Session,
    node: Node,
    *,
    adapter: NodeAdapter | None = None,
    antizapret_path=None,
) -> AccessPolicyService:
    """AccessPolicyService for a node; adapter and antizapret path default to the node's own."""
    if antizapret_path is None:
        meta = node_metadata_dict(node)
        antizapret_path = Path(str(meta.get("antizapret_path") or get_settings().antizapret_path))
    if adapter is None:
        adapter = get_adapter_for_node(node)
    return AccessPolicyService(
        db,
        antizapret_path=antizapret_path,
        node_id=node.id,
        node_name=node.name,
        adapter=adapter,
    )
