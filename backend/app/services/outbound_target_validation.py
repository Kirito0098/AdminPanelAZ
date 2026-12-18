from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from app.config import get_settings

BLOCKED_TARGET_HINT = "Внутренние адреса запрещены (ALLOW_INTERNAL_NODES=true для разрешения)"


def validate_http_url(url: str, *, label: str = "URL") -> str:
    value = (url or "").strip()
    if not value:
        raise ValueError(f"{label}: укажите адрес")
    if any(ch.isspace() for ch in value) or any(ord(ch) < 0x20 for ch in value):
        raise ValueError(f"{label}: адрес содержит недопустимые символы")
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise ValueError(f"{label}: некорректный адрес") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"{label}: допустимы только схемы http и https")
    if not parsed.hostname:
        raise ValueError(f"{label}: не указан хост")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{label}: адрес не должен содержать логин и пароль")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{label}: некорректный порт") from exc
    _ensure_public_host(parsed.hostname, label=label)
    return value


def validate_syslog_host(host: str, *, label: str = "Syslog-хост") -> str:
    value = (host or "").strip()
    if not value:
        raise ValueError(f"{label}: укажите хост")
    if "://" in value:
        raise ValueError(f"{label}: укажите хост без схемы (например, siem.example.com)")
    if any(ch.isspace() or ch in "/@?#" for ch in value) or any(ord(ch) < 0x20 for ch in value):
        raise ValueError(f"{label}: некорректный хост")
    literal = value[1:-1] if value.startswith("[") and value.endswith("]") else value
    if ":" in literal:
        try:
            ipaddress.ip_address(literal)
        except ValueError as exc:
            raise ValueError(f"{label}: некорректный хост") from exc
        hostname = literal
    else:
        hostname = value
    _ensure_public_host(hostname, label=label)
    return value


def build_syslog_destination(protocol: str, host: str, port: int) -> str:
    host = (host or "").strip()
    if ":" in host and not (host.startswith("[") and host.endswith("]")):
        host = f"[{host}]"
    return f"{protocol}://{host}:{int(port)}"


def _ensure_public_host(hostname: str, *, label: str) -> None:
    if bool(get_settings().allow_internal_nodes):
        return
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_blocked_address(literal):
            raise ValueError(f"{label}: {BLOCKED_TARGET_HINT}")
        return
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError(f"{label}: не удалось разрешить хост {hostname}") from exc
    if not infos:
        raise ValueError(f"{label}: не удалось разрешить хост {hostname}")
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if _is_blocked_address(address):
            raise ValueError(f"{label}: {BLOCKED_TARGET_HINT}")


def _is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or not address.is_global
    )
