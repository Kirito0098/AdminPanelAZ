"""Security settings operations shared by HTTP routers and the Telegram bot."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.services.admin_action_context import AdminActor, audit_admin_action
from app.services.firewall_tools_check import cached_firewall_tools_status
from app.services.ip_restriction import ip_restriction_service
from app.services.security import SecurityService


def _with_firewall_tools(settings: dict) -> dict:
    """Add the iptables/ipset state for the settings page; the per-request IP gate must not wait for it."""
    status = cached_firewall_tools_status()
    return {
        **settings,
        "firewall_tools_ready": status.fully_ready,
        "firewall_tools_detail": status.operational_detail,
    }


def get_security_settings(db: Session) -> dict:
    return _with_firewall_tools(SecurityService().get_settings(db))


def get_scanner_bans() -> list[dict]:
    return ip_restriction_service.get_active_bans()


def update_security_settings(db: Session, changes: dict, actor: AdminActor) -> dict:
    service = SecurityService()
    result = service.update_settings(db, changes)
    if "allowed_ips" in changes:
        ip_restriction_service.release_allowed(result["allowed_ips"])
    service.sync_whitelist_port_firewall(db)
    changed = ", ".join(changes.keys())
    audit_admin_action(
        db,
        actor,
        "security_settings_update",
        changed or "no-op",
        check_enabled=True,
    )
    return _with_firewall_tools(result)


def add_temp_whitelist_entry(db: Session, ip: str, hours: int, actor: AdminActor) -> dict:
    service = SecurityService()
    result = service.add_temp_whitelist(db, ip, hours)
    ip_restriction_service.release_allowed([ip.strip()])
    service.sync_whitelist_port_firewall(db)
    audit_admin_action(
        db,
        actor,
        "security_temp_whitelist",
        f"ip={ip}, hours={hours}",
        check_enabled=True,
    )
    return _with_firewall_tools(result)


def remove_temp_whitelist_entry(db: Session, ip: str, actor: AdminActor) -> dict:
    service = SecurityService()
    result = service.remove_temp_whitelist(db, ip)
    service.sync_whitelist_port_firewall(db)
    audit_admin_action(
        db,
        actor,
        "security_temp_whitelist_remove",
        f"ip={ip.strip()}",
        check_enabled=True,
    )
    return _with_firewall_tools(result)


def unban_scanner_ip_action(db: Session, ip: str, actor: AdminActor) -> str:
    stripped = ip.strip()
    if not ip_restriction_service.unban_ip(stripped):
        raise ValueError("Некорректный IP")
    audit_admin_action(
        db,
        actor,
        "settings_security_unban",
        f"ip={stripped}",
        check_enabled=True,
    )
    return f"IP {ip} разблокирован"


def clear_scanner_bans_action(db: Session, actor: AdminActor) -> str:
    cleared = ip_restriction_service.clear_all_bans()
    audit_admin_action(
        db,
        actor,
        "settings_security_clear_bans",
        f"cleared={cleared}",
        check_enabled=True,
    )
    return "Все баны сканеров сняты"
