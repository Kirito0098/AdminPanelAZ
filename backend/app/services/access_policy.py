"""Client block/expiry policies for OpenVPN and WireGuard (ported from AdminAntizapret 1.9.0)."""

import fcntl
import logging
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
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
    User,
    UserTrafficSample,
    UserTrafficStatProtocol,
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
from app.services.node_http_gate import NodeHttpBusy, NodeHttpTimeout
from app.services.node_manager import get_adapter_for_node, node_metadata_dict
from app.services.openvpn_ban_hook import ensure_openvpn_ban_check
from app.services.openvpn_group import (
    OPENVPN_PROTOCOL_ALL,
    OPENVPN_PROTOCOL_TCP,
    OPENVPN_PROTOCOL_UDP,
    WIREGUARD_PROTOCOL,
)
from app.services.shared_helpers import as_utc
from app.services.traffic.sample_query import created_at_not_indexed
from app.services.traffic_limit import (
    AMNEZIAWG2_PROTOCOL,
    TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED,
    TrafficLimitExceededError,
    get_client_consumed_traffic_bytes,
    get_client_traffic_by_protocol,
    get_traffic_limit_period_bounds,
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
RESTRICTED_CONFIG_DETAIL = (
    "Администратор ограничил этот конфиг (блокировка, лимит трафика или срок), "
    "поэтому удалить его может только администратор"
)

# Old SQLite builds cap a statement at 999 host parameters: policy lookups by client
# name are chunked so a node with thousands of configs keeps working there.
POLICY_NAME_CHUNK = 500

# Sticky user-level block reasons that reconcile_* must never rewrite to manual_permanent.
USER_LEVEL_BLOCK_REASONS = frozenset({"user_suspended", "user_traffic_limit"})


def _banned_clients_lock_dir() -> Path:
    override = os.environ.get("ACCESS_POLICY_LOCK_DIR")
    candidates = [Path(override)] if override else []
    candidates.extend(
        [
            Path("/run/adminpanelaz/locks"),
            Path(tempfile.gettempdir()) / "adminpanelaz-locks",
        ]
    )
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return Path(tempfile.gettempdir())


@contextmanager
def node_banned_clients_lock(node_id: int) -> Iterator[None]:
    """Serialize the read-modify-write of a node's ``banned_clients`` across threads/processes."""
    handle = (_banned_clients_lock_dir() / f"node-{node_id}.lock").open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _runtime_result_error(result) -> str | None:
    """Error text from a runtime block/unblock response; a client with no peers is not an error."""
    if not isinstance(result, dict):
        return None
    success = result.get("success")
    error_count = result.get("error_count")
    try:
        error_count = int(error_count or 0)
    except (TypeError, ValueError):
        error_count = 0
    if success is not False and error_count <= 0:
        return None
    raw_errors = result.get("errors") or []
    messages: list[str] = []
    for entry in raw_errors:
        if isinstance(entry, dict):
            text = entry.get("stderr") or entry.get("error") or entry.get("message")
        else:
            text = entry
        if text:
            messages.append(str(text).strip())
    no_peers = {"пиры клиента не найдены", "no peers", "peers not found"}
    real = [msg for msg in messages if msg.lower() not in no_peers and "не найдены" not in msg.lower()]
    if real:
        return "; ".join(real)
    if success is False and not messages:
        return "операция завершилась с ошибкой"
    if success is False and messages and all(msg.lower() in no_peers or "не найдены" in msg.lower() for msg in messages):
        return None
    if error_count > 0 and not messages:
        return "операция завершилась с ошибкой"
    return None


def is_node_unreachable(exc: Exception) -> bool:
    if isinstance(exc, (NodeHttpBusy, NodeHttpTimeout)):
        return True
    return isinstance(exc, HTTPException) and exc.status_code in (502, 503, 504)


def _exception_text(exc: Exception) -> str:
    return str(exc.detail) if isinstance(exc, HTTPException) else str(exc)


def _runtime_item_errors(items: list[dict]) -> list[str]:
    """Per-client error strings from runtime batch/reapply result items."""
    return [
        f"{item.get('client_name')}: {item['error']}"
        for item in items
        if item.get("error")
    ]


_RUNTIME_POLICY_MODELS = {"wireguard": WgAccessPolicy, "amneziawg2": AmneziaWg2AccessPolicy}


# Transient "cooldown" bans for the OpenVPN disconnect-kick feature: keep a
# client banned for a few seconds so its client auto-reconnect is rejected (the
# VPN app shows an error) instead of silently re-establishing the tunnel. The
# expiry is materialized on the client's policy row (`cooldown_until`) so a panel
# restart inside the window cannot leave the name blocked on the node forever.


def is_cooldown_ban_active(row, now: datetime | None = None) -> bool:
    """True while the disconnect-cooldown ban stored on the policy row has not expired."""
    until = _as_utc(getattr(row, "cooldown_until", None)) if row is not None else None
    if until is None:
        return False
    return until > (_as_utc(now) or _now())


def register_cooldown_ban(db: Session, node_id: int, client_name: str, seconds: float) -> datetime:
    """Persist a transient disconnect ban on the policy row and return its expiry."""
    until = _now() + timedelta(seconds=max(0.0, float(seconds)))
    row = (
        db.query(OpenVpnAccessPolicy)
        .filter_by(node_id=node_id, client_name=client_name)
        .first()
    )
    if row is None:
        row = OpenVpnAccessPolicy(node_id=node_id, client_name=client_name)
        db.add(row)
    row.cooldown_until = until
    db.commit()
    return until


def clear_cooldown_ban(
    db: Session,
    node_id: int,
    client_name: str,
    *,
    expected_expiry: datetime | None = None,
) -> bool:
    """Clear the cooldown ban; a newer ban with another expiry is kept. True when nothing remains."""
    row = (
        db.query(OpenVpnAccessPolicy)
        .filter_by(node_id=node_id, client_name=client_name)
        .first()
    )
    if row is None or row.cooldown_until is None:
        return expected_expiry is None
    if expected_expiry is not None and _as_utc(row.cooldown_until) != _as_utc(expected_expiry):
        return False
    row.cooldown_until = None
    db.commit()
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


def _chunks(values: list[str], size: int = POLICY_NAME_CHUNK) -> list[list[str]]:
    if not values:
        return []
    return [values[start : start + size] for start in range(0, len(values), size)]


def _traffic_limit_window(period_days) -> int | None:
    """Limit window actually used for accounting: periods outside 1/7/30 count all time."""
    try:
        value = int(period_days)
    except (TypeError, ValueError):
        return None
    return value if value in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED else None


def _sticky_reason(row) -> str | None:
    """Return the sticky user-level block reason on a permanent policy row, else None.

    Sticky reasons (user_suspended / user_traffic_limit) survive reconcile_* and are never
    rewritten to manual_permanent / access_expired / traffic_limit.
    """
    reason = (getattr(row, "block_reason", None) or "").strip()
    if getattr(row, "is_permanent_blocked", False) and reason in USER_LEVEL_BLOCK_REASONS:
        return reason
    return None


def _policy_target(vpn_type: VpnType, client_name: str):
    if vpn_type == VpnType.openvpn:
        return OpenVpnAccessPolicy, client_name, VpnConfig.client_name == client_name
    model = AmneziaWg2AccessPolicy if vpn_type == VpnType.amneziawg2 else WgAccessPolicy
    normalized = client_name.strip().lower()
    return model, normalized, func.lower(VpnConfig.client_name) == normalized


def delete_client_access_policies(db: Session, config: VpnConfig) -> int:
    """Delete the access policy row of a client being removed; returns the number of deleted rows.

    WireGuard and AmneziaWG2 policies are keyed by the lower-cased name, so a row still used by
    another config of the same type on the node is kept.
    """
    model, policy_name, same_name = _policy_target(config.vpn_type, config.client_name)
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


def is_technical_deadline(config: VpnConfig, deadline: datetime) -> bool:
    """The term stamped on a config created for an admin (``admin_config_access_term``), not a chosen one."""
    from app.services.user_subscription import MAX_ACCESS_TERM_DAYS

    # A day of slack: a certificate is issued slightly before the config row is created.
    return deadline == as_utc(config.cert_expires_at) or deadline >= as_utc(config.created_at) + timedelta(
        days=MAX_ACCESS_TERM_DAYS - 1
    )


def has_own_restriction(db: Session, config: VpnConfig) -> bool:
    """True if an admin restricted this very config: a block, a traffic limit or an earlier deadline.

    What comes from the owner (suspension, the owner's own limit and ``access_until``) does not count:
    a recreated config gets it again, while the restriction of a single config dies with its policy row.
    Neither does the technical term stamped on a config created for an admin (``admin_config_access_term``):
    it stays on the row when the config is handed over to a user.
    """
    model, policy_name, _ = _policy_target(config.vpn_type, config.client_name)
    row = db.query(model).filter(model.node_id == config.node_id, model.client_name == policy_name).first()
    if row is None:
        return False
    if row.traffic_limit_bytes is not None:
        return True
    if row.is_permanent_blocked and _sticky_reason(row) is None:
        return True
    if row.is_temp_blocked and (row.block_until is None or as_utc(row.block_until) > _now()):
        return True
    deadline = as_utc(row.expires_at if model is WgAccessPolicy else row.access_until)
    if deadline is None or is_technical_deadline(config, deadline):
        return False
    owner = db.get(User, config.owner_id) if config.owner_id else None
    owner_deadline = as_utc(owner.access_until) if owner is not None else None
    return owner_deadline is None or deadline < owner_deadline


def delete_policy_for_deleted_client(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    vpn_type: VpnType,
) -> int:
    """Remove a replica's policy row for a client deleted on primary (if no case twin remains)."""
    model, policy_name, same_name = _policy_target(vpn_type, client_name)
    still_used = (
        db.query(VpnConfig.id)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.vpn_type == vpn_type,
            same_name,
        )
        .first()
    )
    if still_used is not None:
        return 0
    return (
        db.query(model)
        .filter(model.node_id == node_id, model.client_name == policy_name)
        .delete(synchronize_session=False)
    )


def forget_deleted_openvpn_client(db: Session, adapter: NodeAdapter, *, node_id: int, client_name: str) -> None:
    """Remove a deleted OpenVPN client from the node's banned_clients so a new client with that name can connect.

    The client is already gone on the node, so a node error is logged instead of failing the deletion.
    """
    clear_cooldown_ban(db, node_id, client_name)
    svc = AccessPolicyService(db, antizapret_path=get_settings().antizapret_path, node_id=node_id, adapter=adapter)
    try:
        with node_banned_clients_lock(node_id):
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


def reapply_wireguard_blocks(db: Session, node: Node, adapter: NodeAdapter) -> None:
    """Block WireGuard clients again after a client was added or deleted on the node.

    ``client.sh`` finishes both with ``wg syncconf``, which returns every blocked peer from the config file.
    The operation itself already succeeded, so a node error is logged; the periodic policy sync retries.
    """
    node_id = node.id
    try:
        results = policy_service_for_node(db, node, adapter=adapter)._reapply_all_blocked_runtime()
        errors = _runtime_item_errors(results)
    except Exception as exc:  # noqa: BLE001 - see docstring
        db.rollback()
        errors = [_exception_text(exc)]
    if errors:
        logger.warning("WireGuard blocks were not re-applied on node %s: %s", node_id, "; ".join(errors[:5]))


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
        # Opt-in only for an ownership transfer: a stored policy alone is not proof.
        self.require_block_confirmation = False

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

    def _ovpn_traffic_state(
        self,
        row: OpenVpnAccessPolicy | None,
        *,
        client_name: str | None = None,
        sums: dict[str, int] | None = None,
    ) -> dict:
        if row is None:
            name = (client_name or "").strip()
            period_days = None
            limit_bytes = None
        else:
            name = row.client_name
            period_days = row.traffic_limit_period_days
            limit_bytes = row.traffic_limit_bytes

        if sums is None:
            consumed = self._consumed_bytes(name, period_days=period_days, protocol_types=OPENVPN_PROTOCOL_ALL) if name else 0
            udp = (
                self._consumed_bytes(name, period_days=period_days, protocol_types={OPENVPN_PROTOCOL_UDP})
                if name
                else 0
            )
            tcp = (
                self._consumed_bytes(name, period_days=period_days, protocol_types={OPENVPN_PROTOCOL_TCP})
                if name
                else 0
            )
        else:
            consumed = sum(int(sums.get(protocol, 0)) for protocol in OPENVPN_PROTOCOL_ALL) if name else 0
            udp = int(sums.get(OPENVPN_PROTOCOL_UDP, 0)) if name else 0
            tcp = int(sums.get(OPENVPN_PROTOCOL_TCP, 0)) if name else 0

        state = resolve_traffic_limit_state(
            traffic_limit_bytes=limit_bytes,
            traffic_limit_period_days=period_days,
            consumed_bytes=consumed,
        )
        state["traffic_consumed_udp_bytes"] = udp
        state["traffic_consumed_tcp_bytes"] = tcp
        return state

    def _wg_traffic_state(
        self,
        row: WgAccessPolicy | None,
        *,
        client_name: str | None = None,
        sums: dict[str, int] | None = None,
    ) -> dict:
        if row is None:
            name = (client_name or "").strip().lower()
            period_days = None
            limit_bytes = None
        else:
            name = row.client_name
            period_days = row.traffic_limit_period_days
            limit_bytes = row.traffic_limit_bytes

        if sums is None:
            consumed = (
                self._consumed_bytes(name, period_days=period_days, protocol_types=WIREGUARD_PROTOCOL) if name else 0
            )
        else:
            consumed = sum(int(sums.get(protocol, 0)) for protocol in WIREGUARD_PROTOCOL) if name else 0
        return resolve_traffic_limit_state(
            traffic_limit_bytes=limit_bytes,
            traffic_limit_period_days=period_days,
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

    def _read_banned_clients_safe(self) -> set[str]:
        """banned_clients of a node that does not answer counts as empty instead of failing the caller."""
        try:
            return self.read_banned_clients()
        except Exception as exc:  # noqa: BLE001 - an offline node must not break the whole policy list
            logger.warning(
                "banned_clients read failed for node %s: %s",
                self.node_name or self.node_id,
                exc,
            )
            return set()

    def _stored_names_by_identity(self, client_names: list[str]) -> dict[str, list[str]]:
        """Client-name spellings stored on this node, grouped by lower-cased identity."""
        target_ids = {(name or "").strip().lower() for name in client_names if (name or "").strip()}
        if not target_ids:
            return {}
        node_id = self._require_node_id()
        rows = (
            self.db.query(UserTrafficStatProtocol.common_name)
            .filter(UserTrafficStatProtocol.node_id == node_id)
            .distinct()
            .all()
        )
        grouped: dict[str, list[str]] = {}
        for (stored_name,) in rows:
            identity = (stored_name or "").strip().lower()
            if identity in target_ids:
                grouped.setdefault(identity, []).append(stored_name)
        return grouped

    def _consumed_sums_by_window(
        self,
        client_names: list[str],
        *,
        period_days: int | None,
        stored_by_identity: dict[str, list[str]] | None = None,
    ) -> dict[str, dict[str, int]]:
        """Per-protocol bytes for many clients in one query per limit window."""
        def normalize_identity(name: str) -> str:
            return (name or "").strip().lower()

        if period_days is None:
            return get_client_traffic_by_protocol(
                self.db,
                client_names=client_names,
                node_id=self.node_id,
                days=None,
                normalize_identity=normalize_identity,
            )
        if stored_by_identity is None:
            stored_by_identity = self._stored_names_by_identity(client_names)
        stored_to_identity = {
            stored_name: identity for identity, names in stored_by_identity.items() for stored_name in names
        }
        if not stored_to_identity:
            return {}
        period_start, period_end = get_traffic_limit_period_bounds(period_days, now=datetime.now(timezone.utc))
        if period_start is None or period_end is None:
            return {}
        since_dt = _as_utc(period_start).replace(tzinfo=None)
        until_dt = _as_utc(period_end).replace(tzinfo=None)
        total_expr = func.coalesce(UserTrafficSample.delta_received, 0) + func.coalesce(UserTrafficSample.delta_sent, 0)
        created_at = created_at_not_indexed()
        result: dict[str, dict[str, int]] = {}
        for chunk in _chunks(sorted(stored_to_identity)):
            query = self.db.query(
                UserTrafficSample.common_name,
                UserTrafficSample.protocol_type,
                func.sum(total_expr),
            ).filter(
                UserTrafficSample.common_name.in_(chunk),
                UserTrafficSample.node_id == self.node_id,
                created_at >= since_dt,
                created_at < until_dt,
            )
            for stored_name, protocol_type, total in query.group_by(
                UserTrafficSample.common_name, UserTrafficSample.protocol_type
            ).all():
                identity = stored_to_identity.get(stored_name)
                if identity is None:
                    continue
                protocol = (protocol_type or "").strip().lower()
                entry = result.setdefault(identity, {})
                entry[protocol] = entry.get(protocol, 0) + int(total or 0)
        return result

    def _traffic_sums_for_names(
        self, name_windows: list[tuple[str, int | None]]
    ) -> dict[str, dict[str, int]]:
        """One batched traffic lookup per distinct limit window for a set of clients."""
        by_window: dict[int | None, list[str]] = {}
        window_for_key: dict[str, int | None] = {}
        for name, period_days in name_windows:
            key = (name or "").strip().lower()
            if not key:
                continue
            window = _traffic_limit_window(period_days)
            by_window.setdefault(window, []).append(name)
            window_for_key[key] = window
        result: dict[str, dict[str, int]] = {}
        for window, names in by_window.items():
            sums = self._consumed_sums_by_window(names, period_days=window)
            for key, protocols in sums.items():
                if window_for_key.get(key) == window:
                    result[key] = protocols
        return result

    def _policies_by_names(
        self, client_names: list[str]
    ) -> tuple[dict[str, OpenVpnAccessPolicy], dict[str, WgAccessPolicy], dict[str, AmneziaWg2AccessPolicy]]:
        node_id = self._require_node_id()
        names = sorted({name for name in client_names if name})
        ovpn: dict[str, OpenVpnAccessPolicy] = {}
        wg: dict[str, WgAccessPolicy] = {}
        awg2: dict[str, AmneziaWg2AccessPolicy] = {}
        lowered = sorted({(name or "").strip().lower() for name in names if (name or "").strip()})
        for chunk in _chunks(names):
            rows = self.db.query(OpenVpnAccessPolicy).filter(
                OpenVpnAccessPolicy.node_id == node_id,
                OpenVpnAccessPolicy.client_name.in_(chunk),
            )
            for row in rows:
                ovpn[row.client_name] = row
        for chunk in _chunks(lowered):
            for row in self.db.query(WgAccessPolicy).filter(
                WgAccessPolicy.node_id == node_id,
                WgAccessPolicy.client_name.in_(chunk),
            ):
                wg[row.client_name] = row
            for row in self.db.query(AmneziaWg2AccessPolicy).filter(
                AmneziaWg2AccessPolicy.node_id == node_id,
                AmneziaWg2AccessPolicy.client_name.in_(chunk),
            ):
                awg2[row.client_name] = row
        return ovpn, wg, awg2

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
            hook = self._adapter.ensure_openvpn_ban_check()
            if self.require_block_confirmation and (not isinstance(hook, dict) or hook.get("success") is not True):
                raise RuntimeError("Узел не подтвердил проверку запретов OpenVPN")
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

    def _target_reason(self, state: dict, row=None) -> str | None:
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

    def _ovpn_state(
        self,
        row: OpenVpnAccessPolicy,
        now: datetime | None = None,
        *,
        traffic_state: dict | None = None,
    ) -> dict:
        now = _as_utc(now) or _now()
        access_until = _as_utc(row.access_until)
        access_expired = bool(access_until and access_until <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._ovpn_traffic_state(row) if traffic_state is None else traffic_state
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

    def _cleanup_temp_block(self, row, now: datetime) -> bool:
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

    def _openvpn_runtime_ban_active(
        self, node_id: int, client_name: str, row: OpenVpnAccessPolicy | None = None
    ) -> bool:
        """Bans outside the policy row state: the disconnect cooldown and a Buffer Guard temporary ban."""
        if row is not None and row.cooldown_until is not None:
            if is_cooldown_ban_active(row):
                return True
            # Срок вышел — снимаем маркер, иначе строка копит истёкшие кулдауны.
            row.cooldown_until = None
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
        traffic_state = None
        if row is not None:
            sums = self._traffic_sums_for_names([(row.client_name, row.traffic_limit_period_days)]).get(
                row.client_name.strip().lower(), {}
            )
            traffic_state = self._ovpn_traffic_state(row, sums=sums)
        with node_banned_clients_lock(node_id):
            banned = self.read_banned_clients()
            before = set(banned)
            blocked = self._reconcile_openvpn_banned(
                client_name,
                row,
                banned,
                traffic_limit_changed=traffic_limit_changed,
                traffic_state=traffic_state,
            )
            if row is not None:
                # Коммит до сетевых вызовов: write_banned_clients() ходит на узел, и открытая
                # транзакция записи SQLite всё это время блокирует остальных писателей панели.
                self.db.commit()
            if banned != before or self.require_block_confirmation:
                self.write_banned_clients(banned)
        if blocked:
            self._disconnect_blocked_openvpn({client_name})
        if self.require_block_confirmation and (
            not blocked or client_name not in self.read_banned_clients()
            or self._adapter is None
            or any(c.common_name == client_name for c in self._adapter.parse_openvpn_status())
        ):
            raise RuntimeError("Узел не подтвердил блокировку OpenVPN")

    def reconcile_openvpn_many(
        self, client_names: list[str], *, traffic_limit_changed: bool = False, force_write: bool = False
    ) -> set[str]:
        """Reconcile many OpenVPN clients with one banned_clients read and at most one write per node.

        ``force_write`` rewrites the list even when it did not change: the mirror OpenVPN reads is a
        copy of it and may be stale after the list was replaced behind the panel's back.
        """
        names = [name for name in client_names if name]
        if not names and not force_write:
            return set()
        node_id = self._require_node_id()
        rows: dict[str, OpenVpnAccessPolicy] = {}
        for chunk in _chunks(sorted(set(names))):
            for row in self.db.query(OpenVpnAccessPolicy).filter(
                OpenVpnAccessPolicy.node_id == node_id,
                OpenVpnAccessPolicy.client_name.in_(chunk),
            ):
                rows[row.client_name] = row
        sums_by_key = self._traffic_sums_for_names(
            [(row.client_name, row.traffic_limit_period_days) for row in rows.values() if row.traffic_limit_bytes]
        )
        traffic_states = {
            name: self._ovpn_traffic_state(row, sums=sums_by_key.get(name.strip().lower(), {}))
            for name, row in rows.items()
        }
        before_reasons = {name: row.block_reason for name, row in rows.items()}
        with node_banned_clients_lock(node_id):
            banned = self.read_banned_clients()
            before = set(banned)
            blocked = {
                name
                for name in names
                if self._reconcile_openvpn_banned(
                    name,
                    rows.get(name),
                    banned,
                    traffic_limit_changed=traffic_limit_changed,
                    traffic_state=traffic_states.get(name),
                )
            }
            changed_names = {
                name for name, row in rows.items() if row.block_reason != before_reasons.get(name)
            }
            self.db.commit()
            if banned != before or force_write:
                self.write_banned_clients(banned)
        self._disconnect_blocked_openvpn(blocked)
        return changed_names

    def _disconnect_blocked_openvpn(self, blocked: set[str]) -> None:
        """Close open sessions of blocked clients: OpenVPN reads banned_clients only on a new connection.

        The ban itself is already written, so a node error is logged; ``repeat_openvpn_bans`` retries.
        """
        if not blocked or self._adapter is None:
            return
        from app.services.node_sync.vpn_state_sync import disconnect_openvpn_client

        try:
            connected = {client.common_name for client in self._adapter.parse_openvpn_status()}
            errors = [disconnect_openvpn_client(self._adapter, name) for name in sorted(blocked & connected)]
        except Exception as exc:  # noqa: BLE001 - see docstring
            errors = [_exception_text(exc)]
        errors = [error for error in errors if error]
        if errors:
            logger.warning(
                "Blocked OpenVPN clients are still connected on node %s: %s", self.node_id, "; ".join(errors[:5])
            )

    def repeat_openvpn_bans(self) -> None:
        """Repeat every OpenVPN block and unblock the node may have missed; independent of traffic collection."""
        node_id = self._require_node_id()
        self.reconcile_openvpn_many(
            [
                name
                for (name,) in self.db.query(OpenVpnAccessPolicy.client_name).filter_by(node_id=node_id)
                if not is_node_default_policy_client(name)
            ]
        )

    def restore_openvpn_bans(self) -> None:
        """Rebuild the node's ban list from the panel database after a restore dropped banned_clients."""
        node_id = self._require_node_id()
        names = {
            name
            for (name,) in self.db.query(OpenVpnAccessPolicy.client_name).filter_by(node_id=node_id)
            if not is_node_default_policy_client(name)
        }
        names.update(
            name
            for (name,) in self.db.query(OpenVpnBufferGuardEvent.common_name).filter(
                OpenVpnBufferGuardEvent.node_id == node_id,
                OpenVpnBufferGuardEvent.ban_expires_at > _now(),
            )
        )
        self.reconcile_openvpn_many(sorted(names), force_write=True)

    def _reconcile_openvpn_banned(
        self,
        client_name: str,
        row: OpenVpnAccessPolicy | None,
        banned: set[str],
        *,
        traffic_limit_changed: bool = False,
        traffic_state: dict | None = None,
    ) -> bool:
        """Bring the policy row and the node's ban list in line for one client; never touches the node itself.

        True when the policy blocks the client; the short disconnect and Buffer Guard bans end sessions themselves.
        """
        node_id = self._require_node_id()
        if row is None:
            if self._openvpn_runtime_ban_active(node_id, client_name):
                banned.add(client_name)
            else:
                banned.discard(client_name)
            return False
        now = _now()
        self._cleanup_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            row.block_reason = None
        traffic_state = self._ovpn_traffic_state(row) if traffic_state is None else traffic_state
        self._cleanup_ovpn_traffic_limit(row, traffic_state, traffic_limit_changed=traffic_limit_changed)
        state = self._ovpn_state(row, now, traffic_state=traffic_state)
        target_reason = self._target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        if state["is_blocked"] or self._openvpn_runtime_ban_active(node_id, client_name, row):
            banned.add(client_name)
        else:
            banned.discard(client_name)
        return bool(state["is_blocked"])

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

    def openvpn_temp_block_until(self, client_name: str, until: datetime, *, actor: str | None = None) -> dict:
        """Short temporary block with an explicit expiry — HA replicas get the primary's deadline."""
        row = self._get_ovpn(client_name)
        now = _now()
        row.is_temp_blocked = True
        row.is_permanent_blocked = False
        row.block_reason = "manual_temp"
        row.block_started_at = now
        row.block_days = None
        row.block_until = as_utc(until) or now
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
            node_id = self._require_node_id()
            with node_banned_clients_lock(node_id):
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

    @staticmethod
    def _policy_method_key(protocol: str) -> str:
        keys = {"openvpn": "openvpn", "wireguard": "wg", "amneziawg2": "awg2"}
        if protocol not in keys:
            raise ValueError(f"unsupported protocol: {protocol}")
        return keys[protocol]

    def set_reason_block(self, protocol: str, client_name: str, reason: str, *, actor: str | None = None) -> dict:
        """Set a sticky user-level block reason (user_suspended / user_traffic_limit)."""
        if reason not in USER_LEVEL_BLOCK_REASONS:
            raise ValueError(f"unsupported reason: {reason}")
        method_key = self._policy_method_key(protocol)
        row = self._policy_row_by_protocol(protocol, client_name)
        if row.is_permanent_blocked and (row.block_reason or "") == "manual_permanent":
            return getattr(self, f"get_{method_key}_policy")(client_name)
        now = _now()
        row.is_temp_blocked = False
        row.is_permanent_blocked = True
        row.block_reason = reason
        row.block_started_at = now
        row.block_days = None
        row.block_until = None
        row.updated_by = actor
        self.db.commit()
        getattr(self, f"reconcile_{method_key}")(client_name)
        return getattr(self, f"get_{method_key}_policy")(client_name)

    def lift_reason_block(self, protocol: str, client_name: str, reason: str, *, actor: str | None = None) -> dict:
        """Lift only the matching sticky reason; no-op when the row carries another reason."""
        method_key = self._policy_method_key(protocol)
        row = self._policy_row_by_protocol(protocol, client_name)
        if (row.block_reason or "") != reason:
            return getattr(self, f"get_{method_key}_policy")(client_name)
        row.is_permanent_blocked = False
        row.block_reason = None
        row.block_started_at = None
        row.updated_by = actor
        self.db.commit()
        getattr(self, f"reconcile_{method_key}")(client_name)
        return getattr(self, f"get_{method_key}_policy")(client_name)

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

    def _apply_awg2_client_runtime(self, client_name: str, *, is_blocked: bool) -> dict | None:
        normalized = client_name.strip().lower()
        if self._adapter is not None:
            method_name = "block_awg2_client_runtime" if is_blocked else "unblock_awg2_client_runtime"
            method = getattr(self._adapter, method_name, None)
            if callable(method):
                return method(normalized)
            if self.require_block_confirmation:
                raise RuntimeError("Адаптер узла не поддерживает блокировку AWG 2.0")
        if is_blocked:
            return awg2_block_client_runtime(normalized)
        return awg2_unblock_client_runtime(normalized)

    def _awg2_blocked_by_name(self, client_names: list[str] | None = None) -> dict[str, bool]:
        """Fresh ``{client: is_blocked}`` from the DB; the read transaction is closed on return."""
        now = _now()
        query = self.db.query(AmneziaWg2AccessPolicy).filter_by(node_id=self._require_node_id())
        rows = query.populate_existing().all()
        if client_names is not None:
            wanted = set(client_names)
            rows = [row for row in rows if row.client_name in wanted]
        sums_by_key = self._traffic_sums_for_names(
            [(row.client_name, row.traffic_limit_period_days) for row in rows]
        )
        blocked: dict[str, bool] = {}
        for row in rows:
            traffic_state = self._awg2_traffic_state(
                row, sums=sums_by_key.get(row.client_name.strip().lower(), {})
            )
            blocked[row.client_name] = bool(self._awg2_state(row, now, traffic_state=traffic_state)["is_blocked"])
        self.db.commit()
        return blocked

    def _reapply_all_blocked_awg2_runtime(self, *, exclude_client: str | None = None) -> list[dict]:
        self.db.commit()
        excluded = (exclude_client or "").strip().lower()
        blocked = [name for name, is_blocked in self._awg2_blocked_by_name().items() if is_blocked and name != excluded]
        items = self._reblock_runtime_batch(
            blocked,
            node_id=self._require_node_id(),
            apply=self._apply_awg2_client_runtime,
            batch_method="block_awg2_clients_runtime",
            local_batch=awg2_block_clients_runtime,
        )
        if blocked:
            self._confirm_reblocks("amneziawg2", items)
            self._undo_stale_reblocks(
                "amneziawg2", self._awg2_blocked_by_name(blocked), self._apply_awg2_client_runtime
            )
        return items

    def _set_runtime_pending(self, protocol: str, client_names: list[str], pending: bool) -> None:
        """Remember in the DB which blocks and unblocks the node has not confirmed yet.

        The policy already holds the new state, so without the mark the next reconcile would see no
        change and never repeat the command. The commit closes the transaction before the node call.
        """
        if not client_names:
            return
        model = _RUNTIME_POLICY_MODELS[protocol]
        query = self.db.query(model).filter(
            model.node_id == self._require_node_id(),
            model.client_name.in_(client_names),
            func.coalesce(model.runtime_pending, False) != pending,
        )
        # Usually there is nothing to change: do not take the write lock on every pass.
        if query.first() is not None:
            query.update({"runtime_pending": pending, "updated_at": model.updated_at}, synchronize_session=False)
        self.db.commit()

    def _confirm_reblocks(self, protocol: str, items: list[dict]) -> None:
        self._set_runtime_pending(protocol, [item["client_name"] for item in items if not item.get("error")], False)

    def _undo_stale_reblocks(self, protocol: str, blocked_by_name: dict[str, bool], apply) -> None:
        """Bring back clients an admin unblocked while the re-block batch was on its way to the node."""
        stale = [name for name, is_blocked in blocked_by_name.items() if not is_blocked]
        self._set_runtime_pending(protocol, stale, True)
        confirmed: list[str] = []
        for name in stale:
            try:
                error = _runtime_result_error(apply(name, is_blocked=False))
            except Exception as exc:  # noqa: BLE001 - the remaining clients must still be restored
                error = _exception_text(exc)
            if error:
                logger.warning("Runtime unblock of %s after a stale re-block failed: %s", name, error)
            else:
                confirmed.append(name)
        self._set_runtime_pending(protocol, confirmed, False)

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
            items: list[dict] = []
            for name in client_names:
                client_result = results.get(name.strip().lower())
                item: dict = {"client_name": name, "result": client_result}
                runtime_error = _runtime_result_error(client_result)
                if runtime_error:
                    item["error"] = runtime_error
                items.append(item)
            return items
        logger.warning("Runtime re-block of %d clients on node %s failed: %s", len(client_names), node_id, error)
        return [{"client_name": name, "error": error} for name in client_names]

    @staticmethod
    def _reblock_runtime(apply, client_name: str, node_id: int) -> dict:
        """Block one peer; a failure must not leave the remaining blocked peers live."""
        try:
            result = apply(client_name, is_blocked=True)
        except Exception as exc:
            logger.warning("Runtime re-block of %s on node %s failed: %s", client_name, node_id, exc)
            return {"client_name": client_name, "error": str(exc)}
        item: dict = {"client_name": client_name, "result": result}
        runtime_error = _runtime_result_error(result)
        if runtime_error:
            return {"client_name": client_name, "result": result, "error": runtime_error}
        return item

    def _awg2_traffic_state(
        self,
        row: AmneziaWg2AccessPolicy | None,
        *,
        client_name: str | None = None,
        sums: dict[str, int] | None = None,
    ) -> dict:
        if row is None:
            name = (client_name or "").strip().lower()
            period_days = None
            limit_bytes = None
        else:
            name = row.client_name
            period_days = row.traffic_limit_period_days
            limit_bytes = row.traffic_limit_bytes

        if sums is None:
            consumed = (
                self._consumed_bytes(name, period_days=period_days, protocol_types=AMNEZIAWG2_PROTOCOL) if name else 0
            )
        else:
            consumed = sum(int(sums.get(protocol, 0)) for protocol in AMNEZIAWG2_PROTOCOL) if name else 0
        return resolve_traffic_limit_state(
            traffic_limit_bytes=limit_bytes,
            traffic_limit_period_days=period_days,
            consumed_bytes=consumed,
        )

    def _awg2_state(
        self,
        row: AmneziaWg2AccessPolicy,
        now: datetime | None = None,
        *,
        traffic_state: dict | None = None,
    ) -> dict:
        now = _as_utc(now) or _now()
        access_until = _as_utc(row.access_until)
        access_expired = bool(access_until and access_until <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._awg2_traffic_state(row) if traffic_state is None else traffic_state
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
        traffic_state: dict | None = None,
    ) -> bool:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(AmneziaWg2AccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            return False
        now = _now()
        if traffic_state is None:
            traffic_state = self._awg2_traffic_state(row)
        before_blocked = bool(self._awg2_state(row, now, traffic_state=traffic_state)["is_blocked"])
        before_reason = row.block_reason
        self._cleanup_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            # Keep is_permanent_blocked — access schedule must not wipe a manual ban.
            row.block_reason = None
        sticky = _sticky_reason(row)
        # Only a permanent block owned by the traffic limit may be lifted when the limit changes;
        # manual_permanent / sticky user reasons are independent and must survive.
        limit_owned_ban = (row.block_reason or "") == "traffic_limit"
        if not sticky and row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
            row.block_reason = None
        state = self._awg2_state(row, now, traffic_state=traffic_state)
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
        state = self._awg2_state(row, now, traffic_state=traffic_state)
        target_reason = self._target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        after_blocked = bool(state["is_blocked"])
        after_reason = row.block_reason
        runtime_changed = before_blocked != after_blocked or before_reason != after_reason
        apply_now = apply_runtime and (runtime_changed or force_runtime or bool(row.runtime_pending))
        if apply_now:
            row.runtime_pending = True
        # Коммит до сетевых вызовов: ошибка runtime не должна откатывать сохранённое состояние политики.
        self.db.commit()
        if apply_now:
            result = self._apply_awg2_client_runtime(normalized, is_blocked=after_blocked)
            if self.require_block_confirmation and (not isinstance(result, dict) or result.get("success") is not True):
                raise RuntimeError("Узел не подтвердил блокировку AWG 2.0")
            runtime_error = _runtime_result_error(result)
            if runtime_error:
                raise RuntimeError(
                    f"Не удалось применить блокировку AWG 2.0 для {normalized}: {runtime_error}"
                )
            self._set_runtime_pending("amneziawg2", [normalized], False)
            if not after_blocked:
                reapply_results = self._reapply_all_blocked_awg2_runtime(exclude_client=normalized)
                reapply_errors = _runtime_item_errors(reapply_results)
                if reapply_errors:
                    raise RuntimeError(
                        "Не удалось вернуть блокировки AWG 2.0 на узле после снятия блокировки "
                        f"{normalized}: " + "; ".join(reapply_errors)
                    )
        return runtime_changed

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
            result = self._apply_awg2_client_runtime(client_name.strip().lower(), is_blocked=False)
            runtime_error = _runtime_result_error(result)
            if runtime_error:
                raise RuntimeError(
                    f"Не удалось применить блокировку AWG 2.0 для {client_name.strip().lower()}: {runtime_error}"
                )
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

    def _wg_blocked_by_name(self, client_names: list[str] | None = None) -> dict[str, bool]:
        """Fresh ``{client: is_blocked}`` from the DB; the read transaction is closed on return."""
        now = _now()
        query = self.db.query(WgAccessPolicy).filter_by(node_id=self._require_node_id())
        rows = [row for row in query.populate_existing().all() if not is_node_default_policy_client(row.client_name)]
        if client_names is not None:
            wanted = set(client_names)
            rows = [row for row in rows if row.client_name in wanted]
        sums_by_key = self._traffic_sums_for_names(
            [(row.client_name, row.traffic_limit_period_days) for row in rows]
        )
        blocked: dict[str, bool] = {}
        for row in rows:
            traffic_state = self._wg_traffic_state(row, sums=sums_by_key.get(row.client_name.strip().lower(), {}))
            blocked[row.client_name] = bool(self._wg_state(row, now, traffic_state=traffic_state)["is_blocked"])
        self.db.commit()
        return blocked

    def _reapply_all_blocked_runtime(self, *, exclude_client: str | None = None) -> list[dict]:
        self.db.commit()
        excluded = (exclude_client or "").strip().lower()
        blocked = [name for name, is_blocked in self._wg_blocked_by_name().items() if is_blocked and name != excluded]
        items = self._reblock_runtime_batch(
            blocked,
            node_id=self._require_node_id(),
            apply=self._apply_wg_client_runtime,
            batch_method="block_wireguard_clients_runtime",
            local_batch=wg_block_clients_runtime,
            count_wg_calls=True,
        )
        if blocked:
            self._confirm_reblocks("wireguard", items)
            self._undo_stale_reblocks("wireguard", self._wg_blocked_by_name(blocked), self._apply_wg_client_runtime)
        return items

    def _apply_unblock_targets(self, protocol: str, client_names: list[str], apply) -> tuple[list[dict], list[str]]:
        """Unblock each client; one failure is kept for the next pass and does not stop the rest.

        An unreachable node ends the pass at once: every further call would wait for its own timeout.
        """
        self._set_runtime_pending(protocol, client_names, True)
        items: list[dict] = []
        errors: list[str] = []
        confirmed: list[str] = []
        try:
            for name in client_names:
                try:
                    result = apply(name, is_blocked=False)
                except Exception as exc:  # noqa: BLE001 - reported together after the remaining clients
                    if is_node_unreachable(exc):
                        raise
                    errors.append(f"{name}: {_exception_text(exc)}")
                    continue
                items.append({"client_name": name, "result": result})
                runtime_error = _runtime_result_error(result)
                if runtime_error:
                    errors.append(f"{name}: {runtime_error}")
                else:
                    confirmed.append(name)
        finally:
            self._set_runtime_pending(protocol, confirmed, False)
        return items, errors

    def _wg_state(
        self,
        row: WgAccessPolicy,
        now: datetime | None = None,
        *,
        traffic_state: dict | None = None,
    ) -> dict:
        now = _as_utc(now) or _now()
        expires = _as_utc(row.expires_at)
        access_expired = bool(expires and expires <= now)
        block_until = _as_utc(row.block_until)
        temp = bool(row.is_temp_blocked and block_until and block_until > now)
        perm = row.is_permanent_blocked
        traffic_state = self._wg_traffic_state(row) if traffic_state is None else traffic_state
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
        traffic_state: dict | None = None,
    ) -> bool:
        normalized = client_name.strip().lower()
        node_id = self._require_node_id()
        row = (
            self.db.query(WgAccessPolicy)
            .filter_by(node_id=node_id, client_name=normalized)
            .first()
        )
        if row is None:
            return False
        now = _now()
        if traffic_state is None:
            traffic_state = self._wg_traffic_state(row)
        before_blocked = bool(self._wg_state(row, now, traffic_state=traffic_state)["is_blocked"])
        before_reason = row.block_reason
        self._cleanup_temp_block(row, now)
        access_expired = _policy_access_expired(row, now)
        if not access_expired and row.block_reason == "access_expired":
            # Keep is_permanent_blocked — access schedule must not wipe a manual ban.
            row.block_reason = None
        sticky = _sticky_reason(row)
        # Only a permanent block owned by the traffic limit may be lifted when the limit changes;
        # manual_permanent / sticky user reasons are independent and must survive.
        limit_owned_ban = (row.block_reason or "") == "traffic_limit"
        if not sticky and row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
            row.block_reason = None
        state = self._wg_state(row, now, traffic_state=traffic_state)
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
        state = self._wg_state(row, now, traffic_state=traffic_state)
        target_reason = self._target_reason(state, row=row)
        if row.block_reason != target_reason:
            row.block_reason = target_reason
        after_blocked = bool(state["is_blocked"])
        after_reason = row.block_reason
        runtime_changed = before_blocked != after_blocked or before_reason != after_reason
        apply_now = apply_runtime and (runtime_changed or force_runtime or bool(row.runtime_pending))
        if apply_now:
            row.runtime_pending = True
        # Коммит до сетевых вызовов: применение runtime идёт на узел, и открытая
        # транзакция записи SQLite всё это время держит write-lock всей панели.
        self.db.commit()
        if apply_now:
            result = self._apply_wg_client_runtime(normalized, is_blocked=after_blocked)
            if self.require_block_confirmation and (not isinstance(result, dict) or result.get("success") is not True):
                raise RuntimeError("Узел не подтвердил блокировку WG/AWG 1.5")
            runtime_error = _runtime_result_error(result)
            if runtime_error:
                raise RuntimeError(
                    f"Не удалось применить блокировку WG/AWG 1.5 для {normalized}: {runtime_error}"
                )
            self._set_runtime_pending("wireguard", [normalized], False)
            if not after_blocked:
                reapply_results = self._reapply_all_blocked_runtime(exclude_client=normalized)
                reapply_errors = _runtime_item_errors(reapply_results)
                if reapply_errors:
                    raise RuntimeError(
                        "Не удалось вернуть блокировки WG/AWG 1.5 на узле после снятия блокировки "
                        f"{normalized}: " + "; ".join(reapply_errors)
                    )
        return runtime_changed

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
            result = self._apply_wg_client_runtime(client_name.strip().lower(), is_blocked=False)
            runtime_error = _runtime_result_error(result)
            if runtime_error:
                raise RuntimeError(
                    f"Не удалось применить блокировку WG/AWG 1.5 для {client_name.strip().lower()}: {runtime_error}"
                )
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
        ovpn_rows, wg_rows, awg2_rows = self._policies_by_names(client_names)
        sums_cache: dict[int | None, dict[str, dict[str, int]]] = {}
        stored_by_identity: dict[str, list[str]] | None = None
        banned: set[str] | None = None

        def sums_for(window: int | None) -> dict[str, dict[str, int]]:
            nonlocal stored_by_identity
            if window not in sums_cache:
                if window is not None and stored_by_identity is None:
                    stored_by_identity = self._stored_names_by_identity(client_names)
                sums_cache[window] = self._consumed_sums_by_window(
                    client_names,
                    period_days=window,
                    stored_by_identity=stored_by_identity,
                )
            return sums_cache[window]

        result: dict[str, dict] = {}
        for name in client_names:
            key = (name or "").strip().lower()
            by_protocol = display_by_client.get(key, {})
            ovpn_row = ovpn_rows.get(name)
            wg_row = wg_rows.get(key)
            awg2_row = awg2_rows.get(key)

            ovpn_sums = sums_for(_traffic_limit_window(ovpn_row.traffic_limit_period_days) if ovpn_row else None).get(
                key, {}
            )
            ovpn_traffic = self._ovpn_traffic_state(ovpn_row, client_name=name, sums=ovpn_sums)
            if ovpn_row is None:
                if banned is None:
                    banned = self._read_banned_clients_safe()
                ovpn = self._attach_node_context({
                    "is_blocked": name in banned,
                    "block_mode": "none",
                    "access_until": None,
                    **self._traffic_human_fields(ovpn_traffic),
                })
            else:
                ovpn = self._ovpn_state(ovpn_row, traffic_state=ovpn_traffic)

            wg_sums = sums_for(_traffic_limit_window(wg_row.traffic_limit_period_days) if wg_row else None).get(
                key, {}
            )
            if wg_row is None:
                wg = self._attach_node_context({
                    "is_blocked": False,
                    "block_mode": "none",
                    "access_until": None,
                    "expires_at": None,
                    **self._traffic_human_fields(self._wg_traffic_state(None, client_name=key, sums=wg_sums)),
                })
            else:
                wg = self._wg_state(
                    wg_row,
                    traffic_state=self._wg_traffic_state(wg_row, sums=wg_sums),
                )

            awg2_sums = sums_for(
                _traffic_limit_window(awg2_row.traffic_limit_period_days) if awg2_row else None
            ).get(key, {})
            if awg2_row is None:
                awg2 = self._attach_node_context({
                    "is_blocked": False,
                    "block_mode": "none",
                    "access_until": None,
                    "blocked_days_left": None,
                    "block_duration_days": None,
                    "block_until": None,
                    **self._traffic_human_fields(self._awg2_traffic_state(None, client_name=key, sums=awg2_sums)),
                })
            else:
                awg2 = self._awg2_state(
                    awg2_row,
                    traffic_state=self._awg2_traffic_state(awg2_row, sums=awg2_sums),
                )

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
        blocked_clients: list[str] = []
        unblocked_clients: list[str] = []
        pending_clients: set[str] = set()
        changed_runtime_clients: list[tuple[str, bool]] = []

        self.wg_runtime_calls = 0
        rows = self.db.query(WgAccessPolicy).filter_by(node_id=target_node).all()
        sums_by_key = self._traffic_sums_for_names(
            [(row.client_name, row.traffic_limit_period_days) for row in rows]
        )
        for row in rows:
            if is_node_default_policy_client(row.client_name):
                continue
            traffic_state = self._wg_traffic_state(
                row, sums=sums_by_key.get(row.client_name.strip().lower(), {})
            )
            before_blocked = bool(self._wg_state(row, now, traffic_state=traffic_state)["is_blocked"])
            before_reason = row.block_reason
            self._cleanup_temp_block(row, now)
            if row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
                row.block_reason = None
            state = self._wg_state(row, now, traffic_state=traffic_state)
            target_reason = self._target_reason(state, row=row)
            if row.block_reason != target_reason:
                row.block_reason = target_reason
            after_blocked = bool(state["is_blocked"])
            after_reason = row.block_reason
            if before_blocked != after_blocked or before_reason != after_reason:
                changed_runtime_clients.append((row.client_name, after_blocked))
            if after_blocked:
                blocked_clients.append(row.client_name)
            else:
                unblocked_clients.append(row.client_name)
            if row.runtime_pending:
                pending_clients.add(row.client_name)

        # Коммит всегда (даже без изменений строк): runtime-вызовы не должны идти
        # под открытой read-транзакцией SQLite.
        self.db.commit()

        runtime: dict[str, list] = {"blocked": [], "unblocked": []}
        runtime_errors: list[str] = []
        if apply_runtime:
            if sync_all_runtime:
                unblock_targets = unblocked_clients
            else:
                unblock_targets = [
                    name
                    for name in unblocked_clients
                    if (name, False) in changed_runtime_clients
                    or name in pending_clients
                ]
            runtime["unblocked"], runtime_errors = self._apply_unblock_targets(
                "wireguard", unblock_targets, self._apply_wg_client_runtime
            )
            # Every pass repeats all blocks: they live only in the running interface, so a node that was
            # unreachable, rebooted or ran wg syncconf has lost them while the DB still says "blocked".
            runtime["blocked"] = self._reapply_all_blocked_runtime()
            runtime_errors.extend(_runtime_item_errors(runtime["blocked"]))

        if runtime_errors:
            raise RuntimeError(
                "Не удалось применить блокировки WG/AWG 1.5 на узле: " + "; ".join(runtime_errors)
            )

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
        blocked_clients: list[str] = []
        unblocked_clients: list[str] = []
        pending_clients: set[str] = set()
        changed_runtime_clients: list[tuple[str, bool]] = []

        self.wg_runtime_calls = 0
        rows = self.db.query(AmneziaWg2AccessPolicy).filter_by(node_id=target_node).all()
        sums_by_key = self._traffic_sums_for_names(
            [(row.client_name, row.traffic_limit_period_days) for row in rows]
        )
        for row in rows:
            traffic_state = self._awg2_traffic_state(
                row, sums=sums_by_key.get(row.client_name.strip().lower(), {})
            )
            before_blocked = bool(self._awg2_state(row, now, traffic_state=traffic_state)["is_blocked"])
            before_reason = row.block_reason
            self._cleanup_temp_block(row, now)
            if row.block_reason == "traffic_limit" and not traffic_state.get("traffic_limit_exceeded"):
                row.block_reason = None
            state = self._awg2_state(row, now, traffic_state=traffic_state)
            target_reason = self._target_reason(state, row=row)
            if row.block_reason != target_reason:
                row.block_reason = target_reason
            after_blocked = bool(state["is_blocked"])
            after_reason = row.block_reason
            if before_blocked != after_blocked or before_reason != after_reason:
                changed_runtime_clients.append((row.client_name, after_blocked))
            if after_blocked:
                blocked_clients.append(row.client_name)
            else:
                unblocked_clients.append(row.client_name)
            if row.runtime_pending:
                pending_clients.add(row.client_name)

        # Коммит всегда (даже без изменений строк): runtime-вызовы не должны идти
        # под открытой read-транзакцией SQLite.
        self.db.commit()

        runtime: dict[str, list] = {"blocked": [], "unblocked": []}
        runtime_errors: list[str] = []
        if apply_runtime:
            if sync_all_runtime:
                unblock_targets = unblocked_clients
            else:
                unblock_targets = [
                    name
                    for name in unblocked_clients
                    if (name, False) in changed_runtime_clients
                    or name in pending_clients
                ]
            runtime["unblocked"], runtime_errors = self._apply_unblock_targets(
                "amneziawg2", unblock_targets, self._apply_awg2_client_runtime
            )
            # Every pass repeats all blocks: they live only in the running interface, so a node that was
            # unreachable, rebooted or ran wg syncconf has lost them while the DB still says "blocked".
            runtime["blocked"] = self._reapply_all_blocked_awg2_runtime()
            runtime_errors.extend(_runtime_item_errors(runtime["blocked"]))

        if runtime_errors:
            raise RuntimeError(
                "Не удалось применить блокировки AWG 2.0 на узле: " + "; ".join(runtime_errors)
            )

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
        ovpn_names: list[str] = []
        for row in ovpn_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            ovpn_names.append(row.client_name)

        wg_targets = [
            (row.client_name, row.traffic_limit_period_days)
            for row in wg_rows
            if not is_node_default_policy_client(row.client_name)
        ]
        wg_sums = self._traffic_sums_for_names(wg_targets)
        wg_states: dict[str, dict] = {}
        for row in wg_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            key = row.client_name.strip().lower()
            wg_states[key] = self._wg_traffic_state(row, sums=wg_sums.get(key, {}))

        awg2_targets = [
            (row.client_name, row.traffic_limit_period_days)
            for row in awg2_rows
            if not is_node_default_policy_client(row.client_name)
        ]
        awg2_sums = self._traffic_sums_for_names(awg2_targets)
        awg2_states: dict[str, dict] = {}
        for row in awg2_rows:
            if is_node_default_policy_client(row.client_name):
                continue
            key = row.client_name.strip().lower()
            awg2_states[key] = self._awg2_traffic_state(row, sums=awg2_sums.get(key, {}))

        changed += len(self.reconcile_openvpn_many(ovpn_names) or set())
        errors: list[str] = []
        for reconcile, targets, states in (
            (self.reconcile_wg, wg_targets, wg_states),
            (self.reconcile_awg2, awg2_targets, awg2_states),
        ):
            for name, _period in targets:
                try:
                    if reconcile(name, apply_runtime=True, traffic_state=states.get(name.strip().lower())):
                        changed += 1
                except Exception as exc:  # noqa: BLE001 - one client must not leave the others over their limit
                    self.db.rollback()
                    if is_node_unreachable(exc):
                        raise
                    changed += 1
                    errors.append(f"{name}: {_exception_text(exc)}")
        if errors:
            logger.warning(
                "Traffic limit runtime update failed on node %s for %d client(s): %s",
                target_node,
                len(errors),
                "; ".join(errors[:5]),
            )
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
