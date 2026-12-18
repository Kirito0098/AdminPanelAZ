"""Read/write AntiZapret setup file ({antizapret_path}/setup)."""

from __future__ import annotations

import fcntl
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from app.services.atomic_file import atomic_write_text
from app.services.antizapret_params import ANTIZAPRET_PARAMS, KNOWN_SETTING_KEYS

# systemd unit → setup flag that must be enabled for the unit to be monitored.
VPN_MONITOR_SERVICE_FLAGS: dict[str, str] = {
    "openvpn-server@antizapret-udp": "OPENVPN_UDP_ENABLE",
    "openvpn-server@antizapret-tcp": "OPENVPN_TCP_ENABLE",
    "openvpn-server@vpn-udp": "OPENVPN_UDP_ENABLE",
    "openvpn-server@vpn-tcp": "OPENVPN_TCP_ENABLE",
    "wg-quick@antizapret": "WIREGUARD_ENABLE",
    "wg-quick@vpn": "WIREGUARD_ENABLE",
}

_PROTOCOL_ENABLE_ENVS: tuple[str, ...] = (
    "OPENVPN_UDP_ENABLE",
    "OPENVPN_TCP_ENABLE",
    "WIREGUARD_ENABLE",
)

_ServiceT = TypeVar("_ServiceT")


@contextmanager
def setup_file_lock(setup_path: Path) -> Iterator[None]:
    target = Path(setup_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target.with_name(f"{target.name}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def normalize_flag(v: Any) -> str:
    if isinstance(v, (bool, int)):
        return "y" if v else "n"
    s = str(v).lower().strip()
    return "y" if s in ("y", "yes", "true", "1", "on") else "n"


_FLAG_TRUE = frozenset({"y", "yes", "true", "on"})
_FLAG_FALSE = frozenset({"n", "no", "false", "off"})


def _choice_values(param: Mapping[str, Any]) -> list[str]:
    return [str(opt["value"]) for opt in param.get("options", [])]


def read_choice_value(param: Mapping[str, Any], raw: str | None) -> str:
    """Setup value of a choice param; legacy y/n is shown as its numeric equivalent."""
    s = (raw or "").strip().lower()
    if not s:
        return str(param["default"])
    return str(param.get("legacy_flag", {}).get(s, s))


def normalize_choice(param: Mapping[str, Any], value: Any, *, legacy_format: bool = False) -> str:
    """Validate a choice value for writing; in legacy (y/n) setups write y/n back."""
    env = param["env"]
    legacy_map: dict[str, str] = param.get("legacy_flag", {})
    if isinstance(value, bool):
        s = "y" if value else "n"
    else:
        s = str(value).strip().lower()
    if s in _FLAG_TRUE:
        s = legacy_map.get("y", s)
    elif s in _FLAG_FALSE:
        s = legacy_map.get("n", s)
    allowed = _choice_values(param)
    if s not in allowed:
        raise ValueError(f"{env}: недопустимое значение «{value}» (допустимо: {', '.join(allowed)})")
    if legacy_format and legacy_map:
        reverse = {num: flag for flag, num in legacy_map.items()}
        if s not in reverse:
            raise ValueError(
                f"{env}={s} не поддерживается установленной версией AntiZapret-VPN "
                "(в setup старый формат y/n). Обновите AntiZapret-VPN или выберите None / All."
            )
        return reverse[s]
    return s


def normalize_number(param: Mapping[str, Any], value: Any) -> str:
    """Validate a number param for writing; an empty value leaves AntiZapret's own default."""
    s = "" if value is None else str(value).strip()
    if not s:
        return ""
    low, high = int(param["min"]), int(param["max"])
    if not s.isdigit() or not low <= int(s) <= high:
        raise ValueError(f"{param['env']}: ожидается целое число от {low} до {high} или пустое значение")
    return str(int(s))


def normalize_string(param: Mapping[str, Any], value: Any) -> str:
    """Validate a string param; a value without ``pattern`` must stay one setup line."""
    s = "" if value is None else str(value).strip()
    if not s:
        return s
    pattern = param.get("pattern")
    if not pattern:
        # setup is KEY=VALUE read by root scripts: a newline would inject a foreign line.
        if re.fullmatch(r"\S+", s) is None:
            raise ValueError(f"{param['env']}: недопустимые символы")
        return s
    if re.fullmatch(pattern, s) is None:
        raise ValueError(f"{param['env']}: {param.get('pattern_hint', 'недопустимое значение')}")
    port = s.rsplit(":", 1)[-1]
    if port.isdigit() and not 1 <= int(port) <= 65535:
        raise ValueError(f"{param['env']}: порт должен быть от 1 до 65535")
    return s


def normalize_choice_settings(settings: Mapping[str, str]) -> dict[str, str]:
    """Map legacy y/n of choice params (e.g. from an old node agent) to numeric values."""
    result = dict(settings)
    for p in ANTIZAPRET_PARAMS:
        if p["type"] == "choice" and p["key"] in result:
            result[p["key"]] = read_choice_value(p, result[p["key"]])
    return result


def choice_updates_for_agent(updates: Mapping[str, Any]) -> dict[str, Any]:
    """Send choice values that have a y/n equivalent as y/n.

    Node agents before 2.26 know these keys only as flags and write ``normalize_flag(value)``,
    so ``1`` (None) would become ``y``. Newer agents map y/n back to the numeric value.
    """
    result = dict(updates)
    for p in ANTIZAPRET_PARAMS:
        key = p["key"]
        if p["type"] != "choice" or key not in result:
            continue
        try:
            result[key] = normalize_choice(p, result[key], legacy_format=True)
        except ValueError:
            continue
    return result


VERIFIED_WRITE_TYPES = frozenset({"choice", "number"})


def setting_write_mismatch_warnings(requested: Mapping[str, Any], actual: Mapping[str, str]) -> list[str]:
    """Warn when an old node agent stored a choice differently (2/3/4 → n) or skipped a number param."""
    warnings: list[str] = []
    actual = normalize_choice_settings(actual)
    for p in ANTIZAPRET_PARAMS:
        key = p["key"]
        if p["type"] not in VERIFIED_WRITE_TYPES and not p.get("verify_write"):
            continue
        if key not in requested:
            continue
        env = p["env"]
        if p["type"] == "string":
            try:
                wanted = normalize_string(p, requested[key])
            except ValueError:
                continue
            if not wanted:
                continue
            got = actual.get(key)
            if got != wanted:
                warnings.append(
                    f"{env}: на узле записано «{got or '—'}» вместо «{wanted}». "
                    "Обновите node agent панели на узле и сохраните ещё раз."
                )
            continue
        if p["type"] == "flag":
            wanted = normalize_flag(requested[key])
            got = actual.get(key)
            # An old agent drops the unknown key entirely; that only matters when the user turns it on.
            if got != wanted and not (got is None and wanted == "n"):
                warnings.append(
                    f"{env}: на узле записано «{got or 'нет'}» вместо «{wanted}». "
                    "Обновите node agent панели на узле и сохраните ещё раз."
                )
            continue
        if p["type"] == "number":
            try:
                wanted = normalize_number(p, requested[key])
            except ValueError:
                continue
            # A node that does not know the key still runs with AntiZapret's default.
            if key not in actual and wanted not in ("", p.get("placeholder")):
                warnings.append(
                    f"{env}: node agent на узле не знает этот параметр, значение «{wanted}» не записано. "
                    "Обновите node agent панели на узле и сохраните ещё раз."
                )
            continue
        try:
            wanted = normalize_choice(p, requested[key])
        except ValueError:
            continue
        got = actual.get(key)
        if got is not None and got != wanted:
            warnings.append(
                f"{env}: на узле записано «{got}» вместо «{wanted}». "
                "Обновите node agent панели на узле и сохраните ещё раз."
            )
    return warnings


def build_schema() -> list[dict[str, Any]]:
    schema: list[dict[str, Any]] = []
    for p in ANTIZAPRET_PARAMS:
        if p.get("hidden"):
            # Служебные ключи setup: пишет панель из своей карточки, в разделе «Конфиг AntiZapret» их нет.
            continue
        item: dict[str, Any] = {
            "key": p["key"],
            "html_id": p["html_id"],
            "type": p["type"],
            "env": p.get("env", ""),
            "param_label": p.get("param_label", p.get("env", "")),
            "title": p.get("title", ""),
            "description": p.get("description", ""),
        }
        if p.get("verify_write"):
            item["verify_write"] = True
        if p["type"] == "choice":
            item["options"] = [dict(opt) for opt in p.get("options", [])]
        elif p["type"] == "number":
            item["min"] = p["min"]
            item["max"] = p["max"]
            item["placeholder"] = p.get("placeholder", "")
        elif p["type"] == "string" and p.get("placeholder"):
            item["placeholder"] = p["placeholder"]
        schema.append(item)
    return schema


def split_setup_value(raw: str) -> tuple[str, str]:
    """Split the tail after ``KEY=`` into (value, comment); comment keeps ``#`` and starts with a space."""
    hash_index = raw.find("#")
    if hash_index < 0:
        return raw.strip(), ""
    return raw[:hash_index].strip(), f" {raw[hash_index:].strip()}"


def read_setup_line_value(content: str, env_name: str) -> str | None:
    match = re.search(rf"^{re.escape(env_name)}=(.*)$", content, re.M | re.I)
    if not match:
        return None
    return split_setup_value(match.group(1))[0]


def read_setup_env_value(setup_path: Path, env_name: str, default: str = "") -> str:
    try:
        content = setup_path.read_text(encoding="utf-8")
    except OSError:
        return default
    value = read_setup_line_value(content, env_name)
    return value if value else default


def is_setup_flag_enabled(raw: str | None, *, default: bool = True) -> bool:
    """Parse AntiZapret y/n-style flags; empty → default (usually treat as enabled)."""
    s = (raw or "").strip().lower()
    if not s:
        return default
    return s in ("y", "yes", "true", "1", "on")


def is_vpn_monitor_service_expected(
    service_name: str,
    settings: Mapping[str, str],
    *,
    default_enabled: bool = True,
) -> bool:
    """Whether a VPN systemd unit should be monitored given setup enable flags."""
    env_name = VPN_MONITOR_SERVICE_FLAGS.get(service_name)
    if env_name is None:
        return True
    return is_setup_flag_enabled(settings.get(env_name), default=default_enabled)


def filter_vpn_monitor_services(
    services: Sequence[_ServiceT],
    settings: Mapping[str, str],
    *,
    default_enabled: bool = True,
) -> list[_ServiceT]:
    """Drop VPN units disabled in setup (e.g. OPENVPN_TCP_ENABLE=n)."""
    return [
        svc
        for svc in services
        if is_vpn_monitor_service_expected(
            getattr(svc, "name", "") or "",
            settings,
            default_enabled=default_enabled,
        )
    ]


def read_protocol_enable_flags(setup_path: Path) -> dict[str, str]:
    """Return OPENVPN_UDP/TCP_ENABLE and WIREGUARD_ENABLE as y/n (default y)."""
    flags: dict[str, str] = {}
    for env_name in _PROTOCOL_ENABLE_ENVS:
        raw = read_setup_env_value(setup_path, env_name, "y")
        flags[env_name] = "y" if is_setup_flag_enabled(raw, default=True) else "n"
    return flags


_PROTOCOL_FLAG_LINE = re.compile(
    rf"^({'|'.join(_PROTOCOL_ENABLE_ENVS)})=(.*)$", re.MULTILINE
)


def write_protocol_enable_flags(setup_path: Path, flags: Mapping[str, str]) -> None:
    """Persist OPENVPN_UDP/TCP_ENABLE / WIREGUARD_ENABLE after the protocol card toggles units.

    ``setup.sh`` не читает эти ключи при обновлении, но панель читает их для мониторинга и
    авто-перезапуска OpenVPN: без записи выключенный протокол считался бы упавшим, а включённый
    на реплике — отсутствующим.
    """
    wanted = {
        key: "y" if normalize_flag(value) == "y" else "n"
        for key, value in flags.items()
        if key in _PROTOCOL_ENABLE_ENVS
    }
    if not wanted:
        return
    with setup_file_lock(setup_path):
        try:
            content = setup_path.read_text(encoding="utf-8")
        except OSError:
            content = ""

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in wanted:
                return match.group(0)
            current, comment = split_setup_value(match.group(2))
            if current == wanted[key]:
                return match.group(0)
            return f"{key}={wanted[key]}{comment}"

        updated = _PROTOCOL_FLAG_LINE.sub(_replace, content)
        for key, value in wanted.items():
            if not re.search(rf"^{key}=", updated, re.MULTILINE):
                if updated and not updated.endswith("\n"):
                    updated += "\n"
                updated += f"{key}={value}\n"
        if updated != content:
            atomic_write_text(setup_path, updated)


def read_antizapret_settings(setup_path: Path) -> dict[str, str]:
    """Read setup file and return {key: value} for all ANTIZAPRET_PARAMS."""
    try:
        content = setup_path.read_text(encoding="utf-8")
    except OSError:
        content = ""

    settings: dict[str, str] = {}
    for p in ANTIZAPRET_PARAMS:
        key, env, typ, default = p["key"], p["env"], p["type"], p["default"]
        raw = read_setup_line_value(content, env)
        if typ == "string":
            settings[key] = raw if raw else default
        elif typ == "choice":
            settings[key] = read_choice_value(p, raw)
        elif typ == "number":
            settings[key] = raw if raw is not None else default
        else:
            normalized = raw.lower() if raw is not None else ""
            if normalized in ("y", "n"):
                settings[key] = normalized
            else:
                settings[key] = default
                # AntiZapret до 26.10.2026 держал часть флагов числом (DNS_WARP=1|2): показываем y/n.
                legacy_numeric = p.get("legacy_numeric_flag")
                if raw is not None and legacy_numeric and raw in legacy_numeric:
                    settings[key] = legacy_numeric[raw]

    # Legacy BLOCK_ADS → ANTIZAPRET_ADBLOCK (AntiZapret update.sh migrates the same way).
    if read_setup_line_value(content, "ANTIZAPRET_ADBLOCK") is None:
        legacy = read_setup_line_value(content, "BLOCK_ADS")
        if legacy is not None and legacy.lower() in ("y", "n"):
            settings["ANTIZAPRET_ADBLOCK"] = legacy.lower()

    # Protocol enable flags (monitoring / incidents; not in ANTIZAPRET_PARAMS UI schema).
    settings.update(read_protocol_enable_flags(setup_path))
    return settings


def _has_numeric_marker(content: str, markers: Sequence[str]) -> bool:
    """Новый setup хранит режимы WARP числами; в старом там y/n, и y/n никто не прочитает."""
    return any(
        re.search(rf"^{re.escape(env)}=[1-9]\s*(#.*)?$", content, re.M | re.I) for env in markers
    )


def update_antizapret_settings(setup_path: Path, new_settings: dict[str, Any]) -> dict[str, Any]:
    """Apply partial updates to setup file. Unknown keys are ignored."""
    if not isinstance(new_settings, dict):
        raise ValueError("Ожидается JSON-объект")
    with setup_file_lock(setup_path):
        return _update_antizapret_settings_locked(setup_path, new_settings)


def _update_antizapret_settings_locked(setup_path: Path, new_settings: dict[str, Any]) -> dict[str, Any]:
    """Apply partial updates to setup file. Unknown keys are ignored."""
    if not isinstance(new_settings, dict):
        raise ValueError("Ожидается JSON-объект")

    # Accept legacy API key block_ads as ANTIZAPRET_ADBLOCK.
    if "block_ads" in new_settings and "ANTIZAPRET_ADBLOCK" not in new_settings:
        new_settings = {**new_settings, "ANTIZAPRET_ADBLOCK": new_settings["block_ads"]}

    try:
        content = setup_path.read_text(encoding="utf-8")
    except OSError:
        content = ""

    desired: dict[str, str] = {}
    # An absent number line already means AntiZapret's default; do not append an empty one.
    optional_envs = {p["env"] for p in ANTIZAPRET_PARAMS if p["type"] == "number"}
    for p in ANTIZAPRET_PARAMS:
        key = p["key"]
        if key not in new_settings:
            continue
        v = new_settings[key]
        env = p["env"]
        if p["type"] == "flag":
            legacy_numeric = p.get("legacy_numeric_flag")
            if legacy_numeric:
                raw_legacy = read_setup_line_value(content, env)
                if raw_legacy is not None and raw_legacy in legacy_numeric:
                    raise ValueError(
                        f"{env}: в setup старый формат ({env}={raw_legacy}). "
                        "Обновите AntiZapret-VPN на узле — панель записывает y/n."
                    )
            markers = p.get("numeric_markers") or ()
            if markers and not _has_numeric_marker(content, markers):
                raise ValueError(
                    f"{env}: setup узла в старом формате AntiZapret-VPN (нет числовых {', '.join(markers)}). "
                    "Обновите AntiZapret-VPN на узле — панель записывает y/n."
                )
            desired[env] = normalize_flag(v)
        elif p["type"] == "choice":
            legacy_raw = read_setup_line_value(content, env)
            legacy = legacy_raw is not None and legacy_raw.lower() in ("y", "n")
            desired[env] = normalize_choice(p, v, legacy_format=legacy)
        elif p["type"] == "number":
            desired[env] = normalize_number(p, v)
        else:
            desired[env] = normalize_string(p, v)

    if not desired:
        return {
            "success": True,
            "message": "Нечего обновлять",
            "changes": 0,
            "needs_apply": False,
            "warnings": [],
        }

    lines = content.splitlines(keepends=True)

    new_lines: list[str] = []
    found: set[str] = set()
    changes = 0
    migrate_block_ads = "ANTIZAPRET_ADBLOCK" in desired

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            new_lines.append(line)
            continue

        key_part, eq, rest = stripped.partition("=")
        key_part = key_part.strip()
        if not eq:
            new_lines.append(line)
            continue
        # Rename legacy BLOCK_ADS when writing ANTIZAPRET_ADBLOCK (same as update.sh).
        if migrate_block_ads and key_part.upper() == "BLOCK_ADS":
            val = desired["ANTIZAPRET_ADBLOCK"]
            _current, comment = split_setup_value(rest)
            new_lines.append(f"ANTIZAPRET_ADBLOCK={val}{comment}\n")
            found.add("ANTIZAPRET_ADBLOCK")
            changes += 1
            continue
        if key_part in desired:
            val = desired[key_part]
            current_value, comment = split_setup_value(rest)
            found.add(key_part)
            if current_value == val:
                # Same value: do not count a change and do not trigger an antizapret restart.
                new_lines.append(line)
                continue
            new_lines.append(f"{key_part}={val}{comment}\n")
            changes += 1
        else:
            new_lines.append(line)

    for env, val in desired.items():
        if env not in found and (val or env not in optional_envs):
            new_lines.append(f"{env}={val}\n")
            changes += 1

    if changes > 0:
        atomic_write_text(setup_path, "".join(new_lines))

    return {
        "success": True,
        "message": "Настройки сохранены" if changes > 0 else "Нечего обновлять",
        "changes": changes,
        "needs_apply": changes > 0,
        "warnings": [],
    }


def filter_known_keys(updates: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in updates.items() if k in KNOWN_SETTING_KEYS}


OPENVPN_BACKUP_TCP_PORT443_WARNING = (
    "OPENVPN_BACKUP_TCP=y поднимает OpenVPN TCP на 80/443/504/508 и конфликтует с HTTPS панели на 443. "
    "Смените «Публичный порт HTTPS» в Настройки → Адрес сайта и HTTPS (HTTPS_PUBLIC_PORT), "
    "иначе после doall.sh панель может стать недоступна."
)


def panel_https_port_is_443(https_public_port: str | None) -> bool:
    port = (https_public_port or "").strip() or "443"
    return port == "443"


def openvpn_backup_tcp_conflict_warnings(
    new_settings: dict[str, Any],
    *,
    https_public_port: str | None,
) -> list[str]:
    """Soft warnings when enabling OPENVPN_BACKUP_TCP while panel HTTPS is on 443."""
    if "OPENVPN_BACKUP_TCP" not in new_settings:
        return []
    if normalize_flag(new_settings["OPENVPN_BACKUP_TCP"]) != "y":
        return []
    if not panel_https_port_is_443(https_public_port):
        return []
    return [OPENVPN_BACKUP_TCP_PORT443_WARNING]


AZ_PANEL_DOMAIN_CONFLICT_HINT = (
    "Через конфиг AntiZapret этот адрес уходит в туннель, и локальная панель "
    "становится недоступна. Задайте отдельный домен для панели "
    "(например panel.example.com), а для VPN оставьте свой (vpn.example.com)."
)

_AZ_VPN_HOST_SETTING_KEYS = ("openvpn_host", "wireguard_host")


def normalize_hostname(value: str | None) -> str:
    """Normalize a host/domain for equality checks (lowercase, no port/path/scheme)."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    raw = raw.split("/", 1)[0]
    if raw.startswith("[") and "]" in raw:
        raw = raw[1 : raw.index("]")]
    else:
        raw = raw.split(":", 1)[0]
    return raw.rstrip(".")


def default_antizapret_setup_path() -> Path:
    from app.config import get_settings

    return get_settings().antizapret_path / "setup"


def read_az_vpn_hosts(setup_path: Path | None = None) -> set[str]:
    """Return non-empty OPENVPN_HOST / WIREGUARD_HOST from AntiZapret setup."""
    path = setup_path if setup_path is not None else default_antizapret_setup_path()
    hosts: set[str] = set()
    for env_name in ("OPENVPN_HOST", "WIREGUARD_HOST"):
        host = normalize_hostname(read_setup_env_value(path, env_name, ""))
        if host:
            hosts.add(host)
    return hosts


def az_hosts_matching_domain(domain: str | None, setup_path: Path | None = None) -> list[str]:
    """AZ VPN hosts that equal the given panel/shared domain (sorted)."""
    panel = normalize_hostname(domain)
    if not panel:
        return []
    return sorted(host for host in read_az_vpn_hosts(setup_path) if host == panel)


def format_az_panel_domain_conflict_message(
    domain: str | None,
    matching_hosts: list[str] | None = None,
    *,
    setup_path: Path | None = None,
) -> str | None:
    """Human-readable error when panel domain equals AZ VPN host(s)."""
    hosts = matching_hosts if matching_hosts is not None else az_hosts_matching_domain(domain, setup_path)
    if not hosts:
        return None
    host_list = ", ".join(hosts)
    panel = normalize_hostname(domain) or (domain or "").strip()
    return (
        f"Домен панели «{panel}» совпадает с OPENVPN_HOST / WIREGUARD_HOST AntiZapret ({host_list}). "
        f"{AZ_PANEL_DOMAIN_CONFLICT_HINT}"
    )


def az_host_updates_conflict_with_panel_domain(
    new_settings: dict[str, Any],
    panel_domain: str | None,
) -> str | None:
    """Error when saving openvpn_host/wireguard_host equal to panel DOMAIN."""
    panel = normalize_hostname(panel_domain)
    if not panel:
        return None
    colliding: list[str] = []
    for key in _AZ_VPN_HOST_SETTING_KEYS:
        if key not in new_settings:
            continue
        host = normalize_hostname(str(new_settings.get(key) or ""))
        if host and host == panel:
            colliding.append(host)
    if not colliding:
        return None
    unique = sorted(set(colliding))
    return (
        f"Нельзя задать OPENVPN_HOST / WIREGUARD_HOST равным домену панели «{panel}» "
        f"({', '.join(unique)}). {AZ_PANEL_DOMAIN_CONFLICT_HINT}"
    )


def shared_domain_conflicts_with_panel_domain(
    shared_domain: str | None,
    panel_domain: str | None,
) -> str | None:
    """Error when HA shared_domain equals panel DOMAIN (it becomes AZ VPN host)."""
    shared = normalize_hostname(shared_domain)
    panel = normalize_hostname(panel_domain)
    if not shared or not panel or shared != panel:
        return None
    return (
        f"Общий домен HA «{shared}» совпадает с доменом панели. "
        f"Он записывается в OPENVPN_HOST / WIREGUARD_HOST. {AZ_PANEL_DOMAIN_CONFLICT_HINT}"
    )
