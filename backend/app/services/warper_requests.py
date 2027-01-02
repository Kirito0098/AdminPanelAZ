"""Shared request boundary for the panel and VPN node agent."""

from fastapi import HTTPException

from app.services.warper_exits import EXIT_ACTIONS

EXIT_READS = frozenset({
    "list_exits", "get_exit", "get_exit_conflicts", "get_dns_transport",
    "list_exit_domains", "get_exit_domains_text", "list_exit_ips", "get_exit_ips_text",
})
_TEXT_LIMITS = {
    "exit_id": 32, "name": 128, "protocol": 16, "source": 8192, "dns": 255,
    "username": 256, "password": 1024, "dns_transport": 3, "transport": 3,
    "domain": 253, "cidr": 32, "list_name": 16, "catalog_name": 128, "text": 1_048_576,
}


def check_exit_request(action: str, payload: dict) -> None:
    # Never include submitted credentials or proxy links in validation errors.
    if action not in EXIT_ACTIONS:
        raise HTTPException(400, "Неизвестное действие AZ-WARP")
    for key, value in payload.items():
        if key in _TEXT_LIMITS:
            valid = isinstance(value, str) and len(value) <= _TEXT_LIMITS[key] and "\x00" not in value
            if valid and key != "text":
                valid = "\r" not in value and "\n" not in value
        elif key == "mtu" and value == "" and action == "update_exit":
            valid = True
        elif key in ("position", "mtu", "port", "timeout"):
            valid = type(value) is int and 0 < value <= 65535
        elif key in ("disabled", "keep_files", "include_all"):
            valid = isinstance(value, bool)
        else:
            valid = False
        if not valid:
            raise HTTPException(422, "Проверьте параметры выхода AZ-WARP")
