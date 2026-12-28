"""Multi-file AntiZapret editor (ported from AdminAntizapret file_editor.py)."""

import ipaddress
from pathlib import Path

from fastapi import HTTPException, status

from app.config import get_settings

settings = get_settings()

EDITABLE_FILES: dict[str, str] = {
    "include_hosts": "include-hosts.txt",
    "exclude_hosts": "exclude-hosts.txt",
    "include_ips": "include-ips.txt",
    "exclude_ips": "exclude-ips.txt",
    "allow_ips": "allow-ips.txt",
    "drop_ips": "drop-ips.txt",
    "forward_ips": "forward-ips.txt",
    "include_adblock_hosts": "include-adblock-hosts.txt",
    "exclude_adblock_hosts": "exclude-adblock-hosts.txt",
    "remove_hosts": "remove-hosts.txt",
    "deny_ips": "deny-ips.txt",
    "include_warp_hosts": "include-warp-hosts.txt",
    "exclude_warp_hosts": "exclude-warp-hosts.txt",
    "deny_rpz": "deny-rpz.txt",
    "deny2_rpz": "deny2-rpz.txt",
    "deny3_rpz": "deny3-rpz.txt",
    "warp_rpz": "warp-rpz.txt",
    "proxy_rpz": "proxy-rpz.txt",
    "kresd_custom": "custom.lua",
    "kresd_custom2": "custom2.lua",
    "kresd_custom3": "custom3.lua",
}

FILE_TITLES: dict[str, str] = {
    "include_hosts": "Включить домены",
    "exclude_hosts": "Исключить домены",
    "include_ips": "Включить IP/CIDR",
    "exclude_ips": "Исключить IP/CIDR",
    "allow_ips": "Разрешённые IP",
    "drop_ips": "Блокировать IP",
    "forward_ips": "Перенаправлять IP",
    "include_adblock_hosts": "Adblock — включить",
    "exclude_adblock_hosts": "Adblock — исключить",
    "remove_hosts": "Удалить домены",
    "deny_ips": "Запретить входящие IP",
    "include_warp_hosts": "WARP — включить домены",
    "exclude_warp_hosts": "WARP — исключить домены",
    "deny_rpz": "RPZ — блокировка (AntiZapret)",
    "deny2_rpz": "RPZ — блокировка (полный VPN)",
    "deny3_rpz": "RPZ — блокировка (Proxy DNS)",
    "warp_rpz": "RPZ — через WARP",
    "proxy_rpz": "RPZ — через AntiZapret",
    "kresd_custom": "DNS-политики (AntiZapret)",
    "kresd_custom2": "DNS-политики (полный VPN)",
    "kresd_custom3": "DNS-политики (Proxy DNS)",
}

IP_LIST_KEYS = frozenset({"include_ips", "exclude_ips", "allow_ips", "drop_ips", "forward_ips", "deny_ips"})
_MAX_IP_LIST_ERRORS = 10


def normalize_edit_file(file_key: str, content: str) -> str:
    """Check and normalise an IP list; other files stay as they are."""
    return normalize_ip_list(content, EDITABLE_FILES[file_key]) if file_key in IP_LIST_KEYS else content


def normalize_ip_list(content: str, filename: str) -> str:
    """Bring a list to the only form AntiZapret reads: ``a.b.c.d/1..32``.

    parse.sh silently drops a bare IP, ``/0`` and a dotted mask. The panel checks here, so nodes
    with an old agent get a correct list too.
    """
    lines: list[str] = []
    errors: list[str] = []
    for number, raw in enumerate(content.splitlines(), start=1):
        line = raw.strip()
        if not line or not line[0].isalnum():  # parse.sh treats these as comments
            lines.append(raw)
            continue
        value, mark, comment = line.partition("#")
        try:
            network = ipaddress.IPv4Network(value.strip(), strict=False)
            if network.prefixlen == 0:
                raise ValueError
        except ValueError:
            errors.append(f"строка {number}: {line[:60]}")
            continue
        if mark:  # a comment on the same line would spoil the address
            lines.append(f"# {comment.strip()}")
        lines.append(str(network))
    if errors:
        shown = "; ".join(errors[:_MAX_IP_LIST_ERRORS])
        more = f" и ещё {len(errors) - _MAX_IP_LIST_ERRORS}" if len(errors) > _MAX_IP_LIST_ERRORS else ""
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{filename}: нужен IPv4-адрес или подсеть от /1 до /32. {shown}{more}",
        )
    return "\n".join(lines) + ("\n" if content.endswith("\n") else "")


def excluded_inside_routes(include: str, exclude: str) -> list[str]:
    """Exclusions AntiZapret will not honour: it drops only a route that equals the exclusion."""

    def networks(text: str) -> list[ipaddress.IPv4Network]:
        found = []
        for line in text.splitlines():
            try:
                found.append(ipaddress.IPv4Network(line.strip(), strict=False))
            except ValueError:
                continue
        return found

    routes = networks(include)
    return [str(net) for net in networks(exclude) if any(net != route and net.subnet_of(route) for route in routes)]


# Knot Resolver files live in /etc/knot-resolver, not config/; kresd@1 loads custom.lua,
# kresd@2 custom2.lua, kresd@3 custom3.lua (Proxy DNS, AntiZapret-VPN с 19.10.2026).
KRESD_CUSTOM_UNITS: dict[str, str] = {
    "custom.lua": "kresd@1",
    "custom2.lua": "kresd@2",
    "custom3.lua": "kresd@3",
}

# Node agents before 1.11.0 reject these names: their allowlist predates the files.
FILES_SINCE_AGENT_1_11: frozenset[str] = frozenset(
    {
        "include-warp-hosts.txt",
        "exclude-warp-hosts.txt",
        "deny-rpz.txt",
        "deny2-rpz.txt",
        "warp-rpz.txt",
        "proxy-rpz.txt",
        "custom.lua",
        "custom2.lua",
    }
)

# Proxy DNS (третий резолвер kresd@3 и его RPZ) — AntiZapret-VPN с 19.10.2026.
# Агент старше 1.14.0 отвечает на эти имена 400: в его allowlist файлов их нет.
FILES_SINCE_AGENT_1_14: frozenset[str] = frozenset({"custom3.lua", "deny3-rpz.txt"})

# Каждое имя с планкой → версия node agent, которая его впервые принимает.
MIN_AGENT_VERSION_FOR_FILE: dict[str, str] = {
    **dict.fromkeys(FILES_SINCE_AGENT_1_11, "1.11.0"),
    **dict.fromkeys(FILES_SINCE_AGENT_1_14, "1.14.0"),
}
AGENT_GATED_FILES: frozenset[str] = frozenset(MIN_AGENT_VERSION_FOR_FILE)


class ConfigFileUnsupportedError(HTTPException):
    """The node agent is too old to read or write this file."""

    def __init__(self, filename: str):
        version = MIN_AGENT_VERSION_FOR_FILE.get(filename, "1.14.0")
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Обновите node agent панели на узле — файл {filename} поддерживается с node agent {version}",
        )
        self.filename = filename


def is_kresd_custom_key(key: str) -> bool:
    return EDITABLE_FILES.get(key) in KRESD_CUSTOM_UNITS


class FileEditorService:
    def __init__(self, config_dir: Path | None = None):
        self.config_dir = config_dir or settings.antizapret_path / "config"

    def list_files(self) -> list[dict]:
        return [
            {"key": key, "filename": fname, "title": FILE_TITLES.get(key, key)}
            for key, fname in EDITABLE_FILES.items()
        ]
