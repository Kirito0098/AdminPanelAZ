from __future__ import annotations

import logging
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from app.models import Node, VpnType
from app.services.openvpn_pki import batched_profile_files
from app.services.openvpn_remote_hosts import apply_openvpn_remote_hosts, parse_hosts_json
from app.services.profile_files import profile_files_batch_key
from app.services.vpn_profile_visibility import protocol_key_from_file
from app.services.wireguard_endpoint import apply_wireguard_endpoint_host

logger = logging.getLogger(__name__)

# Profile paths per agent request: a node with thousands of profiles is patched in a few
# round-trips instead of one read+write pair per file.
PATCH_PATHS_PER_REQUEST = 200

_WIREGUARD_PROTOCOLS = ("wireguard", "amneziawg", "amneziawg2")


def load_node_remote_hosts(db: Session, node_id: int | None) -> list[str]:
    if not node_id:
        return []
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        return []
    return parse_hosts_json(node.openvpn_remote_hosts)


def _openvpn_profile_paths(adapter, names: list[str]) -> tuple[list[str], list[str]]:
    """Deduplicated .ovpn paths of the given clients, listed in batched requests."""
    listed = batched_profile_files(adapter, [(name, VpnType.openvpn) for name in names]) if names else {}
    paths: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for name in names:
        files = None
        if listed is not None:
            files = listed.get(profile_files_batch_key(name, VpnType.openvpn))
        if files is None:
            try:
                files = adapter.get_profile_files(name, VpnType.openvpn)
            except Exception as exc:  # noqa: BLE001 - one unreadable client must not stop the patch
                warnings.append(f"{name}: {exc}")
                continue
        for item in files:
            path = item.get("path") or ""
            if not path or not path.lower().endswith(".ovpn") or path in seen:
                continue
            seen.add(path)
            paths.append(path)
    return paths, warnings


def patch_remote_hosts_in_files(adapter, hosts: list[str], paths: list[str]) -> dict:
    """Rewrite ``remote`` lines inside the given .ovpn files on the node itself."""
    if not hosts:
        return {"patched": 0, "warnings": []}
    patched = 0
    warnings: list[str] = []
    for path in dict.fromkeys(paths):
        try:
            raw = adapter.read_profile_file(path)
            new = apply_openvpn_remote_hosts(raw, hosts)
            if new != raw:
                adapter.write_profile_file(path, new)
                patched += 1
        except Exception as exc:  # noqa: BLE001 - one unreadable profile must not stop the batch
            warnings.append(f"{path}: {exc}")
    return {"patched": patched, "warnings": warnings}


def _patch_paths_on_the_node(batch_patch, hosts: list[str], paths: list[str]) -> tuple[int, list[str]] | None:
    """Node-side patch over PATCH_PATHS_PER_REQUEST chunks; ``None`` when the route is absent."""
    patched = 0
    warnings: list[str] = []
    for start in range(0, len(paths), PATCH_PATHS_PER_REQUEST):
        try:
            result = batch_patch(hosts, paths[start : start + PATCH_PATHS_PER_REQUEST])
        except Exception as exc:  # noqa: BLE001 - the caller retries file by file
            logger.warning("OpenVPN remote-hosts batch patch unavailable, patching file by file: %s", exc)
            return None
        if result is None:
            return None
        patched += int(result.get("patched") or 0)
        warnings.extend(str(item) for item in result.get("warnings") or [])
    return patched, warnings


def patch_openvpn_profiles_on_node(
    adapter,
    hosts: list[str],
    *,
    client_names: list[str] | None = None,
) -> dict:
    """Rewrite remote lines in on-disk .ovpn files (after add or client.sh 7).

    Empty ``hosts`` is a no-op. When ``client_names`` is set, only those clients are patched.
    Failures on individual files are collected in ``warnings``; they never undo a completed
    create/recreate.
    """
    if not hosts:
        return {"patched": 0, "warnings": []}
    if client_names is not None:
        names = list(client_names)
    else:
        try:
            names = adapter.list_openvpn_clients()
        except Exception as exc:  # noqa: BLE001
            return {"patched": 0, "warnings": [str(exc)]}
    paths, warnings = _openvpn_profile_paths(adapter, names)

    batch_patch = getattr(adapter, "patch_openvpn_profile_remote_hosts", None)
    if batch_patch is not None and paths:
        result = _patch_paths_on_the_node(batch_patch, hosts, paths)
        if result is not None:
            patched, node_warnings = result
            warnings.extend(node_warnings)
            if warnings:
                logger.warning(
                    "OpenVPN remote-hosts disk patch: %s file(s) ok, warnings=%s",
                    patched,
                    warnings,
                )
            return {"patched": patched, "warnings": warnings}

    patched = 0
    fallback = patch_remote_hosts_in_files(adapter, hosts, paths)
    patched += int(fallback["patched"])
    warnings.extend(str(item) for item in fallback["warnings"])
    if warnings:
        logger.warning(
            "OpenVPN remote-hosts disk patch: %s file(s) ok, warnings=%s",
            patched,
            warnings,
        )
    return {"patched": patched, "warnings": warnings}


def wireguard_host_from_adapter(adapter) -> str:
    """Live WIREGUARD_HOST from AntiZapret setup on the node (client.sh source)."""
    try:
        raw = adapter.get_antizapret_settings()
    except Exception as exc:  # noqa: BLE001 — delivery must still return the file
        logger.warning("profile delivery: WIREGUARD_HOST unavailable, keeping profile Endpoint: %s", exc)
        return ""
    if not isinstance(raw, dict):
        return ""
    host = raw.get("wireguard_host")
    if not isinstance(host, str):
        return ""
    return host.strip()


def _needs_wireguard_host(path: str) -> bool:
    return protocol_key_from_file(protocol="", path=path) in _WIREGUARD_PROTOCOLS


def read_profile_file_for_delivery(
    adapter,
    path: str,
    hosts: list[str],
    *,
    wireguard_host: str | None = None,
) -> str:
    """One profile as the client downloads it.

    ``wireguard_host`` lets a caller serving several files resolve WIREGUARD_HOST once for the
    whole delivery instead of asking the node again for every file.
    """
    raw = adapter.read_profile_file(path)
    name = PurePosixPath(path.replace("\\", "/")).name
    if name.lower().endswith(".ovpn"):
        return apply_openvpn_remote_hosts(raw, hosts)
    proto = protocol_key_from_file(protocol="", path=path)
    if proto in _WIREGUARD_PROTOCOLS:
        # GubernievS / AZ-AWG2: Endpoint host is WIREGUARD_HOST, never the OpenVPN remote list.
        # Proxy is opt-in (remotes save with apply_to_wireguard writes WIREGUARD_HOST).
        # Port stays from the profile (stock AWG ports or az-awg2 random UDP from services.env).
        host = wireguard_host if wireguard_host is not None else wireguard_host_from_adapter(adapter)
        return apply_wireguard_endpoint_host(raw, host)
    return raw


def read_profile_files_for_delivery(adapter, paths: list[str], hosts: list[str]) -> list[str]:
    """Several profiles for one delivery: WIREGUARD_HOST is fetched once for the batch."""
    wireguard_host: str | None = None
    if any(_needs_wireguard_host(path) for path in paths):
        wireguard_host = wireguard_host_from_adapter(adapter)
    return [
        read_profile_file_for_delivery(adapter, path, hosts, wireguard_host=wireguard_host)
        for path in paths
    ]
