"""Bounded bridge to AZ-WARP 1.6.1 additional exits, shared by local and agent calls."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

# Resolve only these methods, never arbitrary attributes supplied by a caller.
_CONNECTION = {"protocol", "source", "name", "dns", "dns_transport", "mtu", "username", "password", "port"}
_NO_ID = {"list_exits", "get_exit_conflicts", "get_dns_transport", "set_dns_transport"}
_FIELDS = {
    "list_exits": set(),
    "get_exit_conflicts": set(),
    "get_dns_transport": set(),
    "set_dns_transport": {"transport"},
    "get_exit": set(),
    "test_exit": {"timeout"},
    "add_exit": _CONNECTION | {"disabled"},
    "update_exit": _CONNECTION,
    "remove_exit": {"keep_files"},
    "enable_exit": set(),
    "disable_exit": set(),
    "move_exit": {"position"},
    "list_exit_domains": {"include_all"},
    "get_exit_domains_text": set(),
    "save_exit_domains_text": {"text"},
    "append_exit_domains_text": {"text"},
    "add_exit_domain": {"domain"},
    "remove_exit_domain": {"domain"},
    "list_exit_ips": set(),
    "get_exit_ips_text": set(),
    "save_exit_ips_text": {"text"},
    "append_exit_ips_text": {"text"},
    "add_exit_ip": {"cidr"},
    "remove_exit_ip": {"cidr"},
    "bind_exit_list": {"list_name"},
    "unbind_exit_list": {"list_name"},
    "bind_exit_catalog": {"catalog_name"},
    "unbind_exit_catalog": {"catalog_name"},
}
EXIT_ACTIONS = frozenset(_FIELDS)
_RESERVED = frozenset(
    "default direct local proxy warp wg slave server-slave dns-in tun-in real-dns fakeip-dns all none".split()
)
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_CATALOG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.@!-]{0,127}")
_DOMAIN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
)
_SENSITIVE = re.compile(
    r"://|%3a%2f%2f|(?:private[ _-]?key|preshared[ _-]?key|password|passwd|secret|token|key|auth)\s*[:=]"
    r"|[A-Za-z0-9+/]{43}=|-----BEGIN|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
    re.I,
)
_UNSUPPORTED = "Для управления выходами обновите AZ-WARP на узле до версии 1.6.1 или новее."
_FAILED = "Не удалось выполнить действие AZ-WARP. Проверьте настройки выхода и состояние службы."


def _invalid(detail: str = "Некорректные параметры выхода AZ-WARP") -> HTTPException:
    return HTTPException(400, detail)


def _number(value: Any, upper: int, lower: int = 1) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value):
        value = int(value)
    if type(value) is not int or not lower <= value <= upper:
        raise _invalid()
    return value


def _valid_rule(value: str, *, ip: bool) -> bool:
    if not ip:
        return bool(_DOMAIN.fullmatch(value.lower().removesuffix(".")))
    addr, _, mask = value.partition("/")
    if not re.fullmatch(r"[0-9]{1,2}", mask) or not 1 <= int(mask) <= 32:
        return False
    try:
        packed = ipaddress.IPv4Address(addr).packed
    except ValueError:
        return False
    return packed[0] not in {0, 127} and packed[0] < 224 and packed[:2] != bytes([169, 254])


def _connection(action: str, args: dict[str, Any], validate_path: Callable[..., str]) -> None:
    updating = action == "update_exit"
    if updating and not _CONNECTION.intersection(args):
        raise _invalid("Не указаны изменения выхода")
    if "name" in args and (len(args["name"]) > 128 or _SENSITIVE.search(args["name"])):
        raise _invalid("Проверьте название выхода")
    if "dns" in args and (not updating or args["dns"]):
        try:
            ipaddress.IPv4Address(args["dns"])
        except ValueError:
            raise _invalid("Укажите IPv4-адрес DNS-сервера") from None
    if "dns_transport" in args and args["dns_transport"] not in (("tcp", "udp", "") if updating else ("tcp", "udp")):
        raise _invalid("Для DNS выберите TCP или UDP")
    if "mtu" in args and not (updating and args["mtu"] == ""):
        args["mtu"] = _number(args["mtu"], 1500, 1280)
    if updating and not {"protocol", "source", "username", "password", "port"}.intersection(args):
        return
    proto = args.get("protocol", "")
    src = args.get("source", "").strip()
    if not src or len(src) > 8192 or not proto:
        raise _invalid("Укажите протокол и источник подключения")
    if "://" in src:
        scheme, _, rest = src.partition("://")
        src = scheme.lower() + "://" + rest
    args["source"] = src
    if proto in ("wg", "openvpn", "warp"):
        if proto != "warp" or src not in {"system", "root", "wgcf"}:
            suffix = ".ovpn" if proto == "openvpn" else ".conf"
            args["source"] = validate_path(src, suffix=suffix, empty_detail="Выберите конфигурацию")
    elif proto in ("ss", "slave") and not src.startswith("ss://"):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", src) or not args.get("password"):
            raise _invalid("Укажите адрес, порт и ключ Shadowsocks")
        if "port" in args and "username" in args:
            raise _invalid()
        port = _number(args.pop("username", args.get("port")), 65535)
        args["port"] = port
        return
    else:
        schemes = {"vless": ("vless://",), "hy2": ("hy2://", "hysteria2://"), "ss": ("ss://",), "slave": ("ss://",)}
        if not src.startswith(schemes.get(proto, ())) or not src.split("://", 1)[1] or re.search(r"\s", src):
            raise _invalid("Ссылка не соответствует протоколу выхода")
    if "port" in args or (proto != "openvpn" and {"username", "password"}.intersection(args)):
        raise _invalid()
    if proto == "openvpn" and bool(args.get("username")) != bool(args.get("password")):
        raise _invalid("Укажите и логин, и пароль OpenVPN")


def _arguments(action: str, payload: dict[str, Any], validate_path: Callable[..., str]) -> dict[str, Any]:
    if not isinstance(action, str) or action not in EXIT_ACTIONS or not isinstance(payload, dict):
        raise _invalid()
    fields = _FIELDS[action]
    allowed = fields if action in _NO_ID else fields | {"exit_id"}
    if payload.keys() - allowed:
        raise _invalid()
    args = {k: v for k, v in payload.items() if v is not None}
    for key, value in args.items():
        if key in {"keep_files", "disabled", "include_all"}:
            if type(value) is not bool:
                raise _invalid()
        elif key in {"port", "position", "mtu", "timeout"}:
            if type(value) not in (int, str):
                raise _invalid()
        elif not isinstance(value, str) or "\x00" in value or (key != "text" and not value.isprintable()):
            raise _invalid()
    if action not in _NO_ID:
        eid = args.get("exit_id", "").strip().lower()
        if not _ID.fullmatch(eid) or eid in _RESERVED:
            raise _invalid("Проверьте идентификатор выхода")
        args["exit_id"] = eid
    if action in ("add_exit", "update_exit"):
        _connection(action, args, validate_path)
    elif action == "set_dns_transport" and args.get("transport") not in ("tcp", "udp"):
        raise _invalid("Для DNS выберите TCP или UDP")
    elif action == "test_exit" and "timeout" in args:
        args["timeout"] = _number(args["timeout"], 60)
    elif action == "move_exit":
        args["position"] = _number(args.get("position"), 100000)
    elif "list_name" in fields and args.get("list_name") not in ("gemini", "chatgpt"):
        raise _invalid("Неизвестный встроенный список")
    elif "catalog_name" in fields:
        name = args.get("catalog_name", "")
        if not _CATALOG.fullmatch(name) or ".." in name:
            raise _invalid("Некорректное имя каталога")
    elif "domain" in fields or "cidr" in fields:
        key = "domain" if "domain" in fields else "cidr"
        if not _valid_rule(args.get(key, ""), ip=key == "cidr"):
            raise _invalid("Проверьте формат домена или IPv4-подсети")
    elif "text" in fields:
        if "text" not in args or len(args["text"].encode()) > 1024 * 1024 or _SENSITIVE.search(args["text"]):
            raise _invalid("Проверьте содержимое списка и его размер (до 1 МБ)")
        is_ip = action.endswith("_ips_text")
        for number, line in enumerate(args["text"].splitlines(), 1):
            value = (line.partition("#")[0] if is_ip else line).strip()
            if value and not value.startswith("#") and not _valid_rule(value, ip=is_ip):
                raise _invalid(f"Проверьте строку {number} списка")
    return args


# Upstream may return the raw source or diagnostics. Whitelist both JSON
# keys and value shapes, including nested conflicts and list responses.
_COUNTS = frozenset(
    "port mtu position total_exits domains_count custom_domains_count ip_ranges_count http_code latency_ms".split()
)
_LABELS = frozenset(
    "id name protocol protocol_label kind server transport dns_server dns_transport domain cidr removed ip "
    "type severity higher_exit lower_exit higher_entry lower_entry".split()
)
_ARRAYS = frozenset("lists catalogs custom_domains ip_ranges order ports".split())


def _safe_string(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 256 and value.isprintable() and not _SENSITIVE.search(value)


def _public_entry(data: dict[str, Any]) -> dict[str, Any]:
    public = {}
    for key, value in data.items():
        if key in _COUNTS and (type(value) is int or value is None):
            public[key] = value
        elif key in {"enabled", "changed", "ok"} and isinstance(value, bool):
            public[key] = value
        elif key in _LABELS and (value is None or _safe_string(value)):
            public[key] = value
        elif key in _ARRAYS and isinstance(value, list):
            public[key] = [item for item in value if _safe_string(item) or (key == "ports" and type(item) is int)]
        elif key == "conflicts" and isinstance(value, list):
            public[key] = [_public_entry(item) for item in value if isinstance(item, dict)]
    if {"higher_exit", "lower_exit", "higher_entry", "lower_entry"} <= public.keys():
        public["message"] = (
            f"{public['higher_exit']} · {public['higher_entry']} имеет приоритет "
            f"перед {public['lower_exit']} · {public['lower_entry']}"
        )
    return public


def _safe_data(action: str, data: Any) -> Any:
    if action in ("get_exit_domains_text", "get_exit_ips_text"):
        if not isinstance(data, str) or _SENSITIVE.search(data):
            raise HTTPException(502, "Не удалось безопасно прочитать список выхода")
        return data
    if action in ("list_exits", "get_exit_conflicts", "list_exit_domains", "list_exit_ips") and not isinstance(
        data, list
    ):
        raise HTTPException(502, _FAILED)
    if action == "get_exit" and not isinstance(data, dict):
        raise HTTPException(502, _FAILED)
    if action in ("list_exit_domains", "list_exit_ips"):
        return [v for v in data if _safe_string(v) and _valid_rule(v, ip=action == "list_exit_ips")]
    if action in ("list_exits", "get_exit_conflicts"):
        return [_public_entry(item) for item in data if isinstance(item, dict)]
    if action == "test_exit":
        # Upstream derives ip from a remote response. Never forward a raw body.
        test = {k: v for k, v in _public_entry(data).items() if k in {"ok", "http_code", "latency_ms"}}
        if isinstance(data.get("ip"), str):
            try:
                test["ip"] = str(ipaddress.ip_address(data["ip"]))
            except ValueError:
                pass
        return test
    return _public_entry(data) if isinstance(data, dict) else None


def exits_action(
    api: Any,
    action: str,
    payload: dict[str, Any],
    validate_path: Callable[..., str],
) -> dict[str, Any]:
    args = _arguments(action, payload, validate_path)
    if action.startswith("append_exit_"):
        target = action.removeprefix("append_")
        current = exits_action(api, "get_" + target, {"exit_id": args["exit_id"]}, validate_path)["data"]
        existing = {line.partition("#")[0].strip().lower() for line in current.splitlines()}
        additions = dict.fromkeys(line.strip() for line in args["text"].splitlines() if line.strip().lower() not in existing)
        if not additions:
            return {"data": None, "message": "Все записи уже добавлены"}
        separator = "\n" if current and not current.endswith("\n") else ""
        text = current + separator + "\n".join(additions) + "\n"
        return exits_action(api, "save_" + target, {"exit_id": args["exit_id"], "text": text}, validate_path)
    method = getattr(api, action, None)
    if not callable(method):
        raise HTTPException(501, _UNSUPPORTED)
    try:
        result = method(**args)
    except (AttributeError, NotImplementedError, ImportError):
        # Some WARPER versions expose the facade but not the optional exits module.
        raise HTTPException(501, _UNSUPPORTED) from None
    except Exception:  # noqa: BLE001 - upstream errors may contain credentials
        raise HTTPException(502, _FAILED) from None
    if action == "get_dns_transport":
        if result not in ("tcp", "udp"):
            raise HTTPException(502, _FAILED)
        return {"data": result, "message": "Транспорт DNS получен"}
    if not getattr(result, "ok", False):
        if action == "test_exit" and isinstance(getattr(result, "data", None), dict):
            return {"data": {**_safe_data(action, result.data), "ok": False}, "message": "Выход недоступен"}
        raise HTTPException(502, _FAILED)
    try:
        data = _safe_data(action, getattr(result, "data", None))
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(502, _FAILED) from None
    message = "Изменения применены"
    if action.startswith(("get_", "list_")):
        message = "Данные получены"
    elif action == "test_exit":
        message = "Выход доступен" if data.get("ok") else "Выход недоступен"
    return {"data": data, "message": message}
