"""iptables/ipset (IPv4): panel port accessible only from whitelist IPs."""

from __future__ import annotations

import ipaddress
import logging
import os
import shlex
import subprocess
from typing import Iterable

from app.config import DEFAULT_BACKEND_PORT
from app.services.shared_helpers import env_bool as _env_bool

logger = logging.getLogger(__name__)

CHAIN_V4 = "AA_PANEL_WHITELIST"
IPSET_ALLOW_V4 = "aa_panel_allow_v4"
COMMENT_JUMP_V4 = "aa-panel-port-jump-v4"
IPSET_ALLOW_V6_LEGACY = "aa_panel_allow_v6"
COMMENT_JUMP_V6_LEGACY = "aa-panel-port-jump-v6"


def _panel_port() -> int:
    raw = (os.getenv("BACKEND_PORT", str(DEFAULT_BACKEND_PORT)) or "").strip()
    try:
        return max(1, min(65535, int(raw)))
    except ValueError:
        return DEFAULT_BACKEND_PORT


class PanelPortFirewall:
    def __init__(
        self,
        *,
        firewall_enabled: bool | None = None,
        dry_run: bool | None = None,
    ) -> None:
        self.firewall_enabled = (
            firewall_enabled
            if firewall_enabled is not None
            else _env_bool("IP_SCANNER_FIREWALL_ENABLED", True)
        )
        self.dry_run = dry_run if dry_run is not None else _env_bool("IP_SCANNER_FIREWALL_DRY_RUN", False)
        self._active_port: int | None = None

    @staticmethod
    def _run_command(args: list[str]) -> tuple[bool, str]:
        """``(True, stdout)`` on success, ``(False, error text)`` on failure."""
        if args[0] in ("iptables", "ip6tables"):
            # Без -w команда сразу падает, если iptables занят другим процессом.
            args = [args[0], "-w", "5", *args[1:]]
        try:
            result = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if result.returncode == 0:
                return True, result.stdout or ""
            stderr = (result.stderr or result.stdout or "").strip()
            return False, stderr
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    @staticmethod
    def _ipset_entry(entry: str) -> str | None:
        value = (entry or "").strip()
        if not value:
            return None
        try:
            if "/" in value:
                network = ipaddress.ip_network(value, strict=False)
                if network.version != 4:
                    return None
                return str(network)
            addr = ipaddress.ip_address(value)
            if addr.version != 4:
                return None
            return f"{addr}/32"
        except ValueError:
            return None

    def _ipv4_entries(self, allowed_ips: Iterable[str]) -> list[str]:
        entries: list[str] = []
        for raw in allowed_ips:
            normalized = self._ipset_entry(raw)
            if normalized:
                entries.append(normalized)
        return entries

    def _ensure_ipset(self) -> bool:
        ok, err = self._run_command(
            [
                "ipset",
                "create",
                IPSET_ALLOW_V4,
                "hash:net",
                "family",
                "inet",
                "hashsize",
                "4096",
                "maxelem",
                "65536",
                "-exist",
            ]
        )
        if not ok:
            logger.warning("ipset create %s failed: %s", IPSET_ALLOW_V4, err)
        return ok

    def _flush_ipset(self, name: str) -> None:
        self._run_command(["ipset", "flush", name])

    def _populate_ipset(self, entries: list[str]) -> None:
        self._flush_ipset(IPSET_ALLOW_V4)
        for entry in entries:
            ok, err = self._run_command(["ipset", "add", IPSET_ALLOW_V4, entry, "-exist"])
            if not ok:
                logger.warning("ipset add %s -> %s failed: %s", IPSET_ALLOW_V4, entry, err)

    def _ensure_chain(self) -> bool:
        # -N падает, если цепочка уже есть — это нормально.
        self._run_command(["iptables", "-N", CHAIN_V4])
        # DROP только после успешного RETURN, иначе панель закроется для всех.
        steps = (
            ["iptables", "-F", CHAIN_V4],
            # Health checks, the console menu and diagnostics come from the server itself.
            ["iptables", "-A", CHAIN_V4, "-i", "lo", "-j", "RETURN"],
            [
                "iptables",
                "-A",
                CHAIN_V4,
                "-m",
                "set",
                "--match-set",
                IPSET_ALLOW_V4,
                "src",
                "-j",
                "RETURN",
            ],
            ["iptables", "-A", CHAIN_V4, "-j", "DROP"],
        )
        for args in steps:
            ok, err = self._run_command(args)
            if not ok:
                logger.error("panel firewall: %s failed: %s", " ".join(args), err)
                return False
        return True

    def _remove_jump_rules(self, table_cmd: str, comment: str) -> bool:
        ok, out = self._run_command([table_cmd, "-S", "INPUT"])
        if not ok:
            return False
        for line in (out or "").splitlines():
            if comment not in line or "-j" not in line:
                continue
            if not line.startswith("-A INPUT"):
                continue
            rule = line.replace("-A INPUT", "", 1).strip()
            if not rule:
                continue
            parts = ["-D", "INPUT"] + shlex.split(rule)
            deleted, err = self._run_command([table_cmd] + parts)
            if not deleted:
                logger.error("panel firewall: %s -D INPUT %s failed: %s", table_cmd, rule, err)
                ok = False
        return ok

    def _ensure_jump(self, *, port: int) -> bool:
        check = [
            "iptables",
            "-C",
            "INPUT",
            "-p",
            "tcp",
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            COMMENT_JUMP_V4,
            "-j",
            CHAIN_V4,
        ]
        exists, _ = self._run_command(check)
        if exists:
            return True
        self._remove_jump_rules("iptables", COMMENT_JUMP_V4)
        ok, err = self._run_command(
            [
                "iptables",
                "-I",
                "INPUT",
                "-p",
                "tcp",
                "--dport",
                str(port),
                "-m",
                "comment",
                "--comment",
                COMMENT_JUMP_V4,
                "-j",
                CHAIN_V4,
            ]
        )
        if not ok:
            logger.error("panel firewall: jump INPUT tcp/%s -> %s failed: %s", port, CHAIN_V4, err)
        return ok

    def _cleanup_legacy_ipv6(self) -> None:
        self._remove_jump_rules("ip6tables", COMMENT_JUMP_V6_LEGACY)
        self._run_command(["ipset", "flush", IPSET_ALLOW_V6_LEGACY])

    def disable(self, *, port: int | None = None) -> bool:
        port = port or self._active_port or _panel_port()
        if self.dry_run:
            logger.info("panel port firewall dry-run disable port=%s", port)
            self._active_port = None
            return True
        if not self.firewall_enabled:
            return True

        if not self._remove_jump_rules("iptables", COMMENT_JUMP_V4):
            # Пустой ipset при живом переходе = DROP для всех.
            logger.error("panel firewall: failed to remove whitelist jump for port %s, ipset kept", port)
            return False
        self._flush_ipset(IPSET_ALLOW_V4)
        self._cleanup_legacy_ipv6()
        self._active_port = None
        return True

    def sync(self, allowed_ips: Iterable[str], *, port: int | None = None) -> bool:
        port = port or _panel_port()
        v4_entries = self._ipv4_entries(allowed_ips)

        if self.dry_run:
            logger.info(
                "panel port firewall dry-run sync port=%s v4=%s",
                port,
                len(v4_entries),
            )
            self._active_port = port
            return True

        if not self.firewall_enabled:
            return False

        if not v4_entries:
            return self.disable(port=port)

        if not self._ensure_ipset():
            return False

        self._populate_ipset(v4_entries)
        if not self._ensure_chain() or not self._ensure_jump(port=port):
            return False
        self._cleanup_legacy_ipv6()
        self._active_port = port
        return True


panel_port_firewall = PanelPortFirewall()
