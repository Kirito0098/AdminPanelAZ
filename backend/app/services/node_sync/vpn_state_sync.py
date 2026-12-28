"""HA auto-sync: copy VPN crypto state (WireGuard conf + OpenVPN easyrsa3) from primary to replica."""

from __future__ import annotations

import io
import logging
import tarfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, VpnType
from app.services.access_policy import AccessPolicyService, policy_service_for_node
from app.services.node_sync.openvpn_pki_state import (
    PkiState,
    newly_revoked_clients,
    read_pki_state,
    server_identity_changed,
)
from app.services.node_sync.openvpn_restart import OPENVPN_SERVER_UNITS, restart_all_openvpn_servers
from app.services.openvpn_pki import validate_all_openvpn_profiles

logger = logging.getLogger(__name__)

WIREGUARD_INTERFACES = ("antizapret", "vpn")
MAX_HA_CRYPTO_ARCHIVE_BYTES = 256 * 1024 * 1024


class Awg2NotInstalledError(RuntimeError):
    """AZ-AWG2 is missing on the replica; its state was not touched."""


class Awg2EmptyStateError(RuntimeError):
    """Primary AZ-AWG2 is installed but has no exportable amneziawg/ + clients/ files."""


AWG2_REPLICA_NOT_INSTALLED_MSG = (
    "AWG 2.0 установлен на primary, но не установлен на реплике. "
    "Установите AWG 2.0 на реплике и повторите синхронизацию."
)
AWG2_PRIMARY_EMPTY_STATE_MSG = (
    "На primary нет состояния AWG 2.0 (пустые конфиги сервера). "
    "Дождитесь завершения установки на primary и повторите синхронизацию."
)


def _ensure_crypto_archive_size(archive: bytes, *, source: str) -> bytes:
    if len(archive) > MAX_HA_CRYPTO_ARCHIVE_BYTES:
        limit_mb = MAX_HA_CRYPTO_ARCHIVE_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=502,
            detail=f"Архив криптосостояния {source} превышает допустимый размер ({limit_mb} МБ)",
        )
    return archive


def _archive_awg2_state_status(data: bytes) -> str:
    """full (clients present) | installed_empty (server config, zero clients) | missing."""
    if not data:
        return "missing"
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            has_amnezia = False
            has_clients = False
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                name = member.name
                if name.startswith("amneziawg/") and name != "amneziawg/":
                    has_amnezia = True
                elif name.startswith("clients/") and name != "clients/":
                    has_clients = True
            if has_amnezia and has_clients:
                return "full"
            if has_amnezia:
                return "installed_empty"
            return "missing"
    except tarfile.TarError:
        return "missing"


def _with_clients_placeholder(data: bytes) -> bytes:
    """Agents up to 1.18.3 refuse an archive without files in ``clients/``, so the last client could not be removed."""
    buffer = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as source,
        tarfile.open(fileobj=buffer, mode="w:gz") as target,
    ):
        for member in source.getmembers():
            target.addfile(member, source.extractfile(member) if member.isfile() else None)
        placeholder = tarfile.TarInfo("clients/.empty")
        placeholder.mode = 0o600
        target.addfile(placeholder)
    return buffer.getvalue()


class ReplicaRuntimeError(RuntimeError):
    """Files reached the replica, but its WireGuard / AWG2 runtime did not apply them."""


def _error_detail(exc: Exception) -> str:
    detail = getattr(exc, "detail", None)
    if detail is not None:
        return str(detail)
    return str(exc)


def _archive_has_wireguard_profile_files(data: bytes) -> bool:
    if not data:
        return False
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            return any(
                member.isfile()
                and (
                    member.name.startswith("client/wireguard/")
                    or member.name.startswith("client/amneziawg/")
                )
                for member in archive.getmembers()
            )
    except tarfile.TarError:
        return False


def _copy_client_wireguard_profiles_from_primary(
    primary_adapter,
    replica_adapter,
    client_name: str,
) -> int:
    files = primary_adapter.get_profile_files(client_name, VpnType.wireguard)
    copied = 0
    for entry in files:
        path = entry.get("path")
        if not path:
            continue
        content = primary_adapter.read_profile_file(path)
        replica_adapter.write_profile_file(path, content)
        copied += 1
    return copied


def _copy_all_wireguard_profiles_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    client_name: str | None = None,
) -> None:
    archive = _ensure_crypto_archive_size(
        primary_adapter.export_wireguard_client_profiles_archive(),
        source="WG/AWG 1.5",
    )
    if _archive_has_wireguard_profile_files(archive):
        replica_adapter.import_wireguard_client_profiles_archive(archive)
        return

    if client_name:
        copied = _copy_client_wireguard_profiles_from_primary(
            primary_adapter,
            replica_adapter,
            client_name,
        )
        if copied:
            logger.warning(
                "HA crypto sync: primary WG profile archive empty; copied %s file(s) for client %s",
                copied,
                client_name,
            )
            return

    if archive:
        # Empty target state (last client deleted) must still clear the replica directories;
        # a modern agent accepts an archive with zero profile files.
        replica_adapter.import_wireguard_client_profiles_archive(archive)
        return

    raise HTTPException(
        status_code=500,
        detail=(
            "На primary нет файлов профилей WG/AWG 1.5 для копирования на replica. "
            "Проверьте node agent и каталог client/wireguard на основном узле."
        ),
    )


def _mirror_wireguard_server_configs(primary_adapter, replica_adapter) -> None:
    """Copy WG server .conf from primary and remove extras on replica."""
    primary_files = set(primary_adapter.list_wireguard_server_config_files())
    for interface in WIREGUARD_INTERFACES:
        conf_name = f"{interface}.conf"
        if conf_name in primary_files:
            content = primary_adapter.read_wireguard_server_config(interface)
            replica_adapter.write_wireguard_server_config(interface, content)
    interface_files = {f"{interface}.conf" for interface in WIREGUARD_INTERFACES}
    replica_files = set(replica_adapter.list_wireguard_server_config_files()) & interface_files
    for extra in sorted(replica_files - primary_files):
        replica_adapter.delete_wireguard_server_config_file(extra)


def prune_replica_vpn_clients(primary_adapter, replica_adapter) -> dict[str, object]:
    """Remove VPN clients that exist on replica but not on primary."""
    primary_ovpn = set(primary_adapter.list_openvpn_clients())
    primary_wg = set(primary_adapter.list_wireguard_clients())
    removed_ovpn: list[str] = []
    removed_wg: list[str] = []
    errors: list[str] = []

    for client_name in replica_adapter.list_openvpn_clients():
        if client_name in primary_ovpn:
            continue
        try:
            replica_adapter.delete_openvpn_client(client_name)
            removed_ovpn.append(client_name)
        except Exception as exc:
            errors.append(f"openvpn {client_name}: {_error_detail(exc)}")

    for client_name in replica_adapter.list_wireguard_clients():
        if client_name in primary_wg:
            continue
        try:
            replica_adapter.delete_wireguard_client(client_name)
            removed_wg.append(client_name)
        except Exception as exc:
            errors.append(f"wireguard {client_name}: {_error_detail(exc)}")

    return {
        "removed_ovpn": removed_ovpn,
        "removed_wg": removed_wg,
        "errors": errors,
        "success": not errors,
    }


def sync_wireguard_state_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    client_name: str | None = None,
    db: Session | None = None,
    replica_node: Node | None = None,
) -> None:
    """Copy WireGuard server configs and all WG/AWG profile files from primary to replica."""
    # Blocks are runtime-only (peer removed); syncconf from primary configs brings them back.
    reblock = db is not None and replica_node is not None
    runtime_error: str | None = None
    try:
        _mirror_wireguard_server_configs(primary_adapter, replica_adapter)

        runtime = replica_adapter.apply_wireguard_runtime()
        if not runtime.get("success"):
            errors = runtime.get("errors") or []
            runtime_error = "; ".join(
                str(entry.get("stderr") or entry.get("error") or entry)
                for entry in errors
            ) or "WireGuard runtime apply failed"
            logger.warning(
                "HA crypto sync: wg syncconf partial failure on replica (configs copied): %s",
                runtime_error,
            )

        _copy_all_wireguard_profiles_from_primary(
            primary_adapter,
            replica_adapter,
            client_name=client_name,
        )
    except Exception:
        if reblock:
            _reapply_blocks_after_failure(_reapply_blocked_wireguard_policies, db, replica_node, replica_adapter)
        raise

    if reblock:
        _reapply_blocked_wireguard_policies(db, replica_node, replica_adapter)
    if runtime_error is not None:
        raise ReplicaRuntimeError(f"WG/AWG 1.5 на реплике не применён (файлы скопированы): {runtime_error}")


def _empty_profile_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz"):
        pass
    return buffer.getvalue()


def copy_openvpn_profiles_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    client_name: str | None = None,
) -> None:
    """Byte-copy .ovpn profile files from primary to replica.

    ``client_name`` copies only that client's profiles, which is all an incremental
    create/renew changes. The whole archive stays for a full sync and as the fallback when
    the primary has no profile files for that client (first push, broken profile generation).
    """
    if client_name:
        copied = _copy_client_openvpn_profiles_from_primary(
            primary_adapter,
            replica_adapter,
            client_name,
        )
        if copied:
            return
    archive = _ensure_crypto_archive_size(
        primary_adapter.export_openvpn_client_profiles_archive(),
        source="OpenVPN",
    )
    if not archive:
        # An empty profile set may come back as zero bytes from an edge agent export.
        # Clear replica profiles only when primary truly has no OpenVPN clients;
        # a broken export while clients still exist stays an error.
        try:
            primary_clients = list(primary_adapter.list_openvpn_clients())
        except Exception as exc:
            raise RuntimeError(
                "Пустой архив OpenVPN-профилей с primary — копия на реплику невозможна"
            ) from exc
        if primary_clients:
            raise RuntimeError(
                "Пустой архив OpenVPN-профилей с primary — копия на реплику невозможна"
            )
        archive = _empty_profile_archive()
    replica_adapter.import_openvpn_client_profiles_archive(archive)


def _copy_client_openvpn_profiles_from_primary(
    primary_adapter,
    replica_adapter,
    client_name: str,
) -> int:
    try:
        files = primary_adapter.get_profile_files(client_name, VpnType.openvpn)
    except Exception as exc:  # noqa: BLE001 - the full archive copy is the safe fallback
        logger.warning(
            "HA crypto sync: profile list for %s failed, copying the whole archive: %s",
            client_name,
            exc,
        )
        return 0
    copied = 0
    for entry in files:
        path = entry.get("path")
        if not path:
            continue
        replica_adapter.write_profile_file(path, primary_adapter.read_profile_file(path))
        copied += 1
    return copied


def _replica_pki_state(replica_adapter) -> PkiState | None:
    try:
        archive = _ensure_crypto_archive_size(
            replica_adapter.export_easyrsa3_archive(),
            source="OpenVPN PKI на реплике",
        )
        return read_pki_state(archive)
    except Exception as exc:
        logger.warning("HA crypto sync: replica PKI state unavailable, OpenVPN will restart: %s", exc)
        return None


def _kill_client_result_error(result) -> str | None:
    if not isinstance(result, dict):
        return None
    if result.get("success") is not False:
        return None
    message = str(result.get("message") or "").strip() or "kill failed"
    lowered = message.lower()
    if "не найден" in lowered or "not found" in lowered:
        return None
    return message


def _disconnect_result_error(result) -> str | None:
    if not isinstance(result, dict):
        return None
    if result.get("success") is not False:
        return None
    message = str(result.get("message") or "").strip() or "disconnect failed"
    lowered = message.lower()
    if "не найден" in lowered or "not found" in lowered:
        return None
    return message


def disconnect_openvpn_client(replica_adapter, client_name: str) -> str | None:
    """Kill the client on every server; agents before 2.26 lack per-unit kill, so fall back to disconnect."""
    kill_errors: list[str] = []
    for unit in OPENVPN_SERVER_UNITS:
        try:
            result = replica_adapter.kill_openvpn_client(unit, client_name)
        except Exception as exc:
            kill_errors.append(f"{unit}: {_error_detail(exc)}")
            continue
        error = _kill_client_result_error(result)
        if error:
            kill_errors.append(f"{unit}: {error}")
    if not kill_errors:
        return None
    try:
        fallback = replica_adapter.disconnect_openvpn_client(client_name)
    except Exception as exc:
        return f"{client_name}: {'; '.join(kill_errors)}; disconnect: {_error_detail(exc)}"
    fallback_error = _disconnect_result_error(fallback)
    if fallback_error:
        return f"{client_name}: {'; '.join(kill_errors)}; disconnect: {fallback_error}"
    return None


def _revoked_clients_to_disconnect(replica_adapter, before: PkiState | None, after: PkiState | None) -> list[str]:
    """Newly revoked clients plus revoked ones still connected: a retry after a sync that
    failed past the import sees nothing newly revoked."""
    names = set(newly_revoked_clients(before, after))
    revoked = set(after.revoked.values()) - after.valid_names if after is not None else set()
    if revoked:
        try:
            connected = {client.common_name for client in replica_adapter.parse_openvpn_status()}
        except Exception as exc:
            logger.warning("HA crypto sync: replica OpenVPN status unavailable: %s", exc)
        else:
            names |= revoked & connected
    return sorted(names)


def _disconnect_openvpn_clients(replica_adapter, client_names: list[str]) -> None:
    failures = [
        failure
        for failure in (disconnect_openvpn_client(replica_adapter, name) for name in client_names)
        if failure
    ]
    if failures:
        raise RuntimeError("Не удалось отключить отозванных клиентов OpenVPN: " + "; ".join(failures))


def _set_openvpn_restart_pending(db: Session | None, replica_node: Node | None, pending: bool) -> None:
    if db is None or replica_node is None:
        return
    replica_node.openvpn_restart_pending = pending
    db.commit()


def clear_openvpn_restart_pending(db: Session | None, replica_node: Node | None) -> None:
    """Settle the owed restart: call only after a successful restart of the replica's
    OpenVPN servers that started once the new server identity was already on disk."""
    _set_openvpn_restart_pending(db, replica_node, False)


def sync_openvpn_pki_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    openvpn_multihome: bool = False,
    db: Session | None = None,
    replica_node: Node | None = None,
    client_name: str | None = None,
) -> None:
    """Copy OpenVPN PKI and .ovpn profiles from primary to replica (no cert re-issue).

    OpenVPN loads ca/cert/key only at start and re-reads ``crl-verify`` on each new
    connection, so servers restart only when the server identity changed; clients
    revoked since the last sync or still connected with a revoked certificate are
    disconnected instead (as ``client.sh`` does).

    After the import the new identity is already on disk, so a retry of a sync that
    failed before the restart sees no change: the owed restart is kept on the replica
    node (``openvpn_restart_pending``) until it succeeds.

    Certificate validation is scoped: an incremental ``client_name`` validates just that
    client's profiles. A full sync skips it — the archive import itself is the proof, and a
    whole-group check walks every profile on the node (Push full validates on its own).
    """
    before = _replica_pki_state(replica_adapter)
    archive = _ensure_crypto_archive_size(
        primary_adapter.export_easyrsa3_archive(),
        source="OpenVPN PKI",
    )
    after = read_pki_state(archive)
    restart_needed = server_identity_changed(before, after)
    if restart_needed:
        _set_openvpn_restart_pending(db, replica_node, True)
    else:
        restart_needed = getattr(replica_node, "openvpn_restart_pending", False) is True
    replica_adapter.import_easyrsa3_archive(archive)
    copy_openvpn_profiles_from_primary(
        primary_adapter,
        replica_adapter,
        client_name=client_name,
    )

    if client_name:
        replica_validation = validate_all_openvpn_profiles(replica_adapter, client_names=[client_name])
        if not replica_validation.ready:
            logger.warning(
                "HA crypto sync: replica OpenVPN profile cert validation issues after copy: %s",
                [
                    {
                        "client": issue.client_name,
                        "file": issue.filename,
                        "status": issue.status,
                        "serial": issue.serial_hex,
                    }
                    for issue in replica_validation.issues
                ],
            )

    if not restart_needed:
        _disconnect_openvpn_clients(replica_adapter, _revoked_clients_to_disconnect(replica_adapter, before, after))
        return

    if openvpn_multihome:
        from app.services.openvpn_multihome import maybe_ensure_openvpn_multihome

        mh = maybe_ensure_openvpn_multihome(replica_adapter, enabled=True) or {}
        restart_result = mh.get("restart") or {
            "restarted": [],
            "skipped": [],
            "failed": [],
            "success": True,
        }
    else:
        restart_result = restart_all_openvpn_servers(replica_adapter)
    if not restart_result.get("success"):
        failed = restart_result.get("failed") or []
        detail = "; ".join(
            str(entry.get("error") or entry.get("unit") or entry)
            for entry in failed
        ) or "OpenVPN restart failed after PKI sync"
        raise HTTPException(status_code=500, detail=detail)
    clear_openvpn_restart_pending(db, replica_node)


def _replica_policy_service(db: Session, replica_node: Node, replica_adapter) -> AccessPolicyService:
    return policy_service_for_node(
        db,
        replica_node,
        adapter=replica_adapter,
        antizapret_path=get_settings().antizapret_path,
    )


def _raise_reblock_errors(results: list[dict], protocol: str, replica_node: Node) -> None:
    failed = [f"{item['client_name']}: {item['error']}" for item in results if item.get("error")]
    if failed:
        raise RuntimeError(
            f"Не удалось вернуть блокировки {protocol} на реплике {replica_node.name}: " + "; ".join(failed)
        )


def _reapply_blocked_awg2_policies(db: Session, replica_node: Node, replica_adapter) -> None:
    results = _replica_policy_service(db, replica_node, replica_adapter)._reapply_all_blocked_awg2_runtime()
    _raise_reblock_errors(results, "AWG 2.0", replica_node)


def _reapply_blocked_wireguard_policies(db: Session, replica_node: Node, replica_adapter) -> None:
    results = _replica_policy_service(db, replica_node, replica_adapter)._reapply_all_blocked_runtime()
    _raise_reblock_errors(results, "WG/AWG 1.5", replica_node)


def _reapply_blocks_after_failure(reapply, db: Session, replica_node: Node, replica_adapter) -> None:
    try:
        reapply(db, replica_node, replica_adapter)
    except Exception as exc:
        logger.warning("HA crypto sync: re-block after failure on %s also failed: %s", replica_node.name, exc)


def _restore_openvpn_bans(db: Session, replica_node: Node, replica_adapter) -> None:
    try:
        _replica_policy_service(db, replica_node, replica_adapter).restore_openvpn_bans()
    except Exception as exc:  # noqa: BLE001 - reported together with the other protocols' errors
        raise RuntimeError(
            f"Не удалось вернуть блокировки OpenVPN на реплике {replica_node.name}: {exc}"
        ) from exc


def reapply_blocked_runtime_policies(db: Session, replica_node: Node, replica_adapter, *, awg2: bool) -> None:
    """Re-block clients on a replica after the HA restore and the copy of its policy rows."""
    errors: list[str] = []
    try:
        _restore_openvpn_bans(db, replica_node, replica_adapter)
    except RuntimeError as exc:
        errors.append(str(exc))
    try:
        _reapply_blocked_wireguard_policies(db, replica_node, replica_adapter)
    except RuntimeError as exc:
        errors.append(str(exc))
    if awg2:
        try:
            _reapply_blocked_awg2_policies(db, replica_node, replica_adapter)
        except RuntimeError as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError("; ".join(errors))


def sync_amneziawg2_state_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    db: Session | None = None,
    replica_node: Node | None = None,
) -> None:
    """Copy AZ-AWG2 state archive from primary to replica and apply runtime."""
    health = replica_adapter.get_awg2_health()
    if not health.get("installed"):
        raise Awg2NotInstalledError(AWG2_REPLICA_NOT_INSTALLED_MSG)

    archive = _ensure_crypto_archive_size(
        primary_adapter.export_awg2_state_archive(),
        source="AZ-AWG2",
    )
    state = _archive_awg2_state_status(archive)
    if state == "missing":
        raise Awg2EmptyStateError(AWG2_PRIMARY_EMPTY_STATE_MSG)
    if state == "installed_empty":
        archive = _with_clients_placeholder(archive)

    reblock = db is not None and replica_node is not None
    try:
        replica_adapter.import_awg2_state_archive(archive)
        runtime = replica_adapter.apply_awg2_runtime()
    except Exception:
        if reblock:
            _reapply_blocks_after_failure(_reapply_blocked_awg2_policies, db, replica_node, replica_adapter)
        raise
    runtime_error: str | None = None
    if not runtime.get("success"):
        runtime_error = "; ".join(str(entry) for entry in runtime.get("errors") or []) or "AWG 2.0 runtime apply failed"
        logger.warning("HA AWG2 runtime apply partial: %s", runtime_error)
    if reblock:
        _reapply_blocked_awg2_policies(db, replica_node, replica_adapter)
    if runtime_error is not None:
        raise ReplicaRuntimeError(f"AWG 2.0 на реплике не применён (файлы скопированы): {runtime_error}")


class _PrimaryReads:
    """Primary adapter that reads each archive or file once for all replicas of a batch."""

    def __init__(self, adapter) -> None:
        self._adapter = adapter
        self._results: dict[tuple, Any] = {}

    def __getattr__(self, name: str):
        method = getattr(self._adapter, name)

        def _read(*args):
            key = (name, args)
            if key not in self._results:
                self._results[key] = method(*args)
            return self._results[key]

        return _read


class _CryptoBatch:
    def __init__(self, clients_by_type: Counter[VpnType]) -> None:
        self._clients_by_type = clients_by_type
        self._primary: _PrimaryReads | None = None
        self._outcomes: dict[tuple[int, VpnType], Exception | None] = {}

    def sync(self, primary_adapter, replica_adapter, vpn_type: VpnType, *, replica_node: Node, client_name, **kwargs):
        key = (replica_node.id, vpn_type)
        if key not in self._outcomes:
            if self._primary is None:
                self._primary = _PrimaryReads(primary_adapter)
            try:
                _copy_vpn_crypto(
                    self._primary,
                    replica_adapter,
                    vpn_type,
                    replica_node=replica_node,
                    # One client: copy only its profiles. Several: one archive with all of them.
                    client_name=client_name if self._clients_by_type[vpn_type] == 1 else None,
                    **kwargs,
                )
                self._outcomes[key] = None
            except Exception as exc:  # noqa: BLE001 - re-raised below for every client of the batch
                self._outcomes[key] = exc
        outcome = self._outcomes[key]
        if outcome is not None:
            raise outcome


_CRYPTO_BATCH: ContextVar[_CryptoBatch | None] = ContextVar("ha_crypto_batch", default=None)


@contextmanager
def shared_crypto_sync(clients_by_type: Counter[VpnType]) -> Iterator[None]:
    """Inside the block each replica gets the primary's VPN state once per protocol.

    A copy always carries every client, so repeating it for each client of a mass
    operation only multiplies transfers and restarts.
    """
    token = _CRYPTO_BATCH.set(_CryptoBatch(clients_by_type))
    try:
        yield
    finally:
        _CRYPTO_BATCH.reset(token)


def sync_vpn_crypto_from_primary(
    primary_adapter,
    replica_adapter,
    vpn_type: VpnType,
    *,
    db: Session | None = None,
    replica_node: Node | None = None,
    client_name: str | None = None,
    openvpn_multihome: bool = False,
) -> None:
    """Copy primary VPN crypto material to replica for HA failover parity."""
    batch = _CRYPTO_BATCH.get()
    copy = batch.sync if batch is not None and replica_node is not None else _copy_vpn_crypto
    copy(
        primary_adapter,
        replica_adapter,
        vpn_type,
        db=db,
        replica_node=replica_node,
        client_name=client_name,
        openvpn_multihome=openvpn_multihome,
    )


def _copy_vpn_crypto(
    primary_adapter,
    replica_adapter,
    vpn_type: VpnType,
    *,
    db: Session | None,
    replica_node: Node | None,
    client_name: str | None,
    openvpn_multihome: bool,
) -> None:
    if vpn_type == VpnType.openvpn:
        sync_openvpn_pki_from_primary(
            primary_adapter,
            replica_adapter,
            openvpn_multihome=openvpn_multihome,
            db=db,
            replica_node=replica_node,
            client_name=client_name,
        )
        return
    if vpn_type == VpnType.amneziawg2:
        sync_amneziawg2_state_from_primary(
            primary_adapter,
            replica_adapter,
            db=db,
            replica_node=replica_node,
        )
        return
    sync_wireguard_state_from_primary(
        primary_adapter,
        replica_adapter,
        client_name=client_name,
        db=db,
        replica_node=replica_node,
    )


def sync_all_vpn_crypto_from_primary(
    primary_adapter,
    replica_adapter,
    *,
    db: Session | None = None,
    replica_node: Node | None = None,
    openvpn_multihome: bool = False,
) -> None:
    """Copy both WireGuard and OpenVPN crypto state from primary to replica."""
    runtime_errors: list[str] = []
    state_errors: list[str] = []
    first_state_error: Exception | None = None
    try:
        sync_wireguard_state_from_primary(
            primary_adapter,
            replica_adapter,
            db=db,
            replica_node=replica_node,
        )
    except ReplicaRuntimeError as exc:
        runtime_errors.append(str(exc))
    sync_openvpn_pki_from_primary(
        primary_adapter,
        replica_adapter,
        openvpn_multihome=openvpn_multihome,
        db=db,
        replica_node=replica_node,
    )
    try:
        primary_has_awg2 = bool(primary_adapter.get_awg2_health().get("installed"))
    except Exception as exc:
        logger.warning("HA full crypto: AWG2 health on primary unavailable: %s", exc)
        primary_has_awg2 = False
    if primary_has_awg2:
        try:
            sync_amneziawg2_state_from_primary(
                primary_adapter,
                replica_adapter,
                db=db,
                replica_node=replica_node,
            )
        except (Awg2NotInstalledError, Awg2EmptyStateError) as exc:
            if first_state_error is None:
                first_state_error = exc
            state_errors.append(str(exc))
        except ReplicaRuntimeError as exc:
            runtime_errors.append(str(exc))
    if first_state_error is not None:
        raise type(first_state_error)("; ".join(state_errors + runtime_errors)) from first_state_error
    if runtime_errors:
        raise ReplicaRuntimeError("; ".join(runtime_errors))


def replicate_primary_crypto_to_replicas(db, group, primary_config) -> dict[str, object]:
    """Copy VPN crypto state from primary to every replica (any sync_mode)."""
    from app.models import SyncStatus
    from app.services.node_manager import get_adapter_for_node
    from app.services.node_sync.group_status import group_is_pending, has_open_problem, notify_replica_drift
    from app.services.node_sync.groups import get_replica_nodes
    from app.services.node_sync.replicate import _primary_adapter

    primary_adapter = _primary_adapter(db, group)
    successes: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    drifts: list[dict[str, object]] = []
    client_name = primary_config.client_name

    for replica_node in get_replica_nodes(db, group):
        try:
            sync_vpn_crypto_from_primary(
                primary_adapter,
                get_adapter_for_node(replica_node),
                primary_config.vpn_type,
                db=db,
                replica_node=replica_node,
                client_name=client_name,
                openvpn_multihome=replica_node.openvpn_multihome,
            )
        except ReplicaRuntimeError as exc:
            logger.warning("HA crypto sync: runtime not applied on replica %s: %s", replica_node.name, exc)
            drifts.append({"node_id": replica_node.id, "node_name": replica_node.name, "error": _error_detail(exc)})
        except Exception as exc:
            logger.warning(
                "HA crypto sync failed on replica %s: %s",
                replica_node.name,
                exc,
            )
            errors.append(
                {
                    "node_id": replica_node.id,
                    "node_name": replica_node.name,
                    "error": _error_detail(exc),
                }
            )
            continue
        successes.append({"node_id": replica_node.id, "node_name": replica_node.name})

    notify_drift = False
    if not group_is_pending(db, group):
        if errors:
            group.sync_status = SyncStatus.failed
            group.last_sync_error = str(errors[0].get("error") or "crypto sync failed")
        elif drifts:
            notify_drift = group.sync_status != SyncStatus.drift
            group.sync_status = SyncStatus.drift
            group.last_sync_error = str(drifts[0]["error"])
        elif successes and not has_open_problem(group):
            group.sync_status = SyncStatus.synced
            group.last_sync_error = None
    db.commit()
    if notify_drift:
        notify_replica_drift(db, group, drifts)

    return {"successes": successes, "errors": errors, "drifts": drifts, "skipped": False}


def heal_crypto_drift(db, group, *, replica_ids: set[int] | None = None) -> dict[str, object]:
    """Incremental reconcile heal: copy VPN crypto state from primary to all replicas."""
    from app.models import Node
    from app.services.node_manager import get_adapter_for_node
    from app.services.node_sync.client_sync import ha_group_lock
    from app.services.node_sync.groups import get_replica_nodes
    from app.services.node_sync.replicate import _primary_adapter

    primary_node = db.get(Node, group.primary_node_id)
    if primary_node is None:
        return {
            "success": False,
            "applied": [],
            "errors": [{"error": f"Primary node {group.primary_node_id} not found"}],
            "drifts": [],
        }

    primary_adapter = _primary_adapter(db, group)
    applied: list[int] = []
    errors: list[dict[str, object]] = []
    drifts: list[dict[str, object]] = []

    replica_nodes = get_replica_nodes(db, group)
    if replica_ids is not None:
        replica_nodes = [node for node in replica_nodes if node.id in replica_ids]

    # Тот же per-group flock, что у синхронизации клиента: хил не должен
    # перемешиваться с операцией, которая копирует крипто на те же реплики.
    with ha_group_lock(group.id):
        for replica_node in replica_nodes:
            try:
                sync_all_vpn_crypto_from_primary(
                    primary_adapter,
                    get_adapter_for_node(replica_node),
                    db=db,
                    replica_node=replica_node,
                    openvpn_multihome=replica_node.openvpn_multihome,
                )
            except ReplicaRuntimeError as exc:
                logger.warning(
                    "HA crypto heal: runtime not applied on replica %s: %s", replica_node.name, exc
                )
                drifts.append(
                    {
                        "node_id": replica_node.id,
                        "node_name": replica_node.name,
                        "error": _error_detail(exc),
                    }
                )
                continue
            except Exception as exc:
                errors.append(
                    {
                        "node_id": replica_node.id,
                        "node_name": replica_node.name,
                        "error": _error_detail(exc),
                    }
                )
                continue
            applied.append(replica_node.id)

    if applied and str(getattr(group, "sync_mode", "")).strip().lower() == "auto":
        from app.services.node_sync.shadow_link import link_shadow_configs_for_group

        link_shadow_configs_for_group(db, group, only_replica_ids=set(applied))
        db.commit()

    return {"success": not errors, "applied": applied, "errors": errors, "drifts": drifts}

