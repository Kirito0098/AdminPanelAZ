"""Helpers for matching VPN profile files on disk to panel clients.

AntiZapret ``client.sh`` renders a profile as ``<prefix>-<client>(-<host>)<tail>``:
``antizapret-petr-(1.2.3.4).ovpn``, ``vpn-petr-(vpn.example.com)-udp.ovpn``,
``antizapret-petr-(1.2.3.4)-wg.conf``, ``antizapret-petr-(1.2.3.4)-am.conf``.
Older upstream releases used the bare host without parentheses
(``antizapret-petr-1.2.3.4.ovpn``, 2025-01..2025-04) and truncated WireGuard /
AmneziaWG names to 18/25 characters, which can cut the IP part mid-octet
(``antizapret-petr-138.124-wg.conf``). Names without a host part at all
(``antizapret-petr.ovpn``, ``vpn-petr-wg.conf``) are accepted as well.

A file belongs to a client only when the whole name between the prefix and the
host/tail equals the client name — never by substring, so client ``petr`` must not
receive ``petrov``'s config.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.models import VpnType

# File name prefixes written by client.sh; the variant (``-udp``/``-tcp``) lives in
# the file tail and in the directory name, not in the prefix.
PROFILE_PREFIXES = (
    "antizapret",
    "vpn",
)

# Tails used by client.sh, longest first: ``<client><tail>`` is a legacy name
# without the host part. Only needed when the caller cannot supply the directory
# suffix, because a client may itself end with ``-udp``/``-tcp``.
_PROFILE_TAILS = (
    "-udp.ovpn",
    "-tcp.ovpn",
    ".ovpn",
    "-wg.conf",
    "-am.conf",
)

_IPV4_HOST_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_TRUNCATED_IP_HOST_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){1,2}\.?$")


def profile_files_batch_key(client_name: str, vpn_type: VpnType | str) -> str:
    vt = vpn_type.value if isinstance(vpn_type, VpnType) else str(vpn_type)
    return f"{client_name}\x1e{vt}"


def _strip_legacy_ip_host(rest: str) -> str:
    """Drop the bare ``-<ip>`` host part of a pre-2025-04 profile name.

    A full IPv4 is always a host. A truncated IP fragment (``138.124``) is only
    treated as a host when it contains a dot: client names cannot contain dots, so
    a dotted tail can never be part of a client name — a bare ``-<digits>`` tail can
    (``petr-138``), and stripping it would hand that client's file to ``petr``.
    """
    stem, sep, host = rest.rpartition("-")
    if not sep or not stem or not host:
        return rest
    if _IPV4_HOST_RE.match(host):
        if all(int(octet) <= 255 for octet in host.rstrip(".").split(".")):
            return stem
        return rest
    if _TRUNCATED_IP_HOST_RE.match(host):
        return stem
    return rest


def extract_client_from_profile_filename(filename: str, *, suffix: str = "") -> str | None:
    """Client name encoded in ``filename``, or ``None`` when it is not a profile name.

    ``suffix`` is the protocol tail of the directory the file came from
    (``.ovpn``, ``-udp.ovpn``, ``-wg.conf``, ``-am.conf``); pass it so a client name
    ending with the same word is not stripped by mistake. Without ``suffix`` the
    known tails are tried instead.
    """
    stem = filename
    if suffix:
        if not filename.endswith(suffix):
            return None
        stem = filename[: -len(suffix)]
    for prefix in PROFILE_PREFIXES:
        token = f"{prefix}-"
        if not stem.startswith(token):
            continue
        rest = stem[len(token) :]
        if not rest:
            return None
        host_at = rest.find("-(")
        if host_at == 0:
            return None
        if host_at > 0:
            return rest[:host_at]
        if not suffix:
            for tail in _PROFILE_TAILS:
                if rest.endswith(tail) and len(rest) > len(tail):
                    rest = rest[: -len(tail)]
                    break
        client = _strip_legacy_ip_host(rest)
        return client or None
    return None


class ProfileDirIndex:
    """Reads every profile directory once, however many clients are looked up."""

    def __init__(self) -> None:
        self._by_client: dict[tuple[Path, str], dict[str, list[Path]]] = {}

    def paths(self, directory: Path, client_name: str, suffix: str) -> list[Path]:
        key = (directory, suffix)
        if key not in self._by_client:
            self._by_client[key] = self._read(directory, suffix)
        return list(self._by_client[key].get(client_name, ()))

    @staticmethod
    def _read(directory: Path, suffix: str) -> dict[str, list[Path]]:
        found: dict[str, list[Path]] = {}
        if not directory.is_dir():
            return found
        for path in sorted(directory.iterdir()):
            client = extract_client_from_profile_filename(path.name, suffix=suffix)
            if client and path.is_file():
                found.setdefault(client, []).append(path)
        return found


def script_profile_name(client_name: str) -> str:
    """Name ``client.sh`` puts into profile file names: it drops ``antizapret-`` and then ``vpn-``.

    AntiZapret's own first client ``antizapret-client`` therefore lives in ``antizapret-client-(host).ovpn``,
    exactly where a client named ``client`` would.
    """
    return client_name.removeprefix("antizapret-").removeprefix("vpn-")
