"""Pure helpers to detect/rewrite AntiZapret proxy.sh DESTINATION in iptables nat rules.

Heuristic for «installed»:
- DNAT in PREROUTING whose --dport is in AZ_PROXY_DPORTS, or
- POSTROUTING SNAT with ``-d <ip>`` (proxy.sh always SNAT to DESTINATION).

Never invokes proxy.sh — callers apply changes via ``iptables`` subprocess only.
"""

from __future__ import annotations

import ipaddress
import re
import shlex
from typing import Iterable

# Listen dports from GubernievS/AntiZapret-VPN proxy.sh (TCP and/or UDP).
AZ_PROXY_DPORTS: frozenset[int] = frozenset(
    {
        80,
        443,
        504,
        508,
        540,
        580,
        50080,
        50443,
        51080,
        51443,
        52080,
        52443,
    }
)

_RULE_LINE_RE = re.compile(r"^(-A\s+\S+\s+)(.+)$")


def _parse_ipv4(value: str) -> str:
    addr = ipaddress.ip_address(value.strip())
    if addr.version != 4:
        raise ValueError("Ожидается IPv4")
    if addr.is_unspecified or addr.is_multicast or addr.is_loopback:
        raise ValueError("Недопустимый IPv4 для DESTINATION")
    return str(addr)


def _is_ipv4_literal(value: str) -> bool:
    try:
        return ipaddress.ip_address(value.strip()).version == 4
    except ValueError:
        return False


def validate_destination_ip(value: str) -> str:
    """Validate and normalize DESTINATION IPv4; raise ValueError if bad."""
    return _parse_ipv4(value)


def _iter_rule_lines(rules_text: str) -> Iterable[str]:
    for raw in rules_text.splitlines():
        line = raw.strip()
        if line.startswith("-A "):
            yield line


def _tokenize_rule(line: str) -> list[str] | None:
    try:
        tokens = shlex.split(line, posix=True)
    except ValueError:
        return None
    if len(tokens) < 2 or tokens[0] != "-A":
        return None
    return tokens


def _find_option_index(tokens: list[str], names: tuple[str, ...]) -> int | None:
    index = 2
    while index < len(tokens) - 1:
        token = tokens[index]
        if token == "--comment":
            index += 2
            continue
        if token in names:
            return index
        index += 1
    return None


def _jump_target(tokens: list[str]) -> str | None:
    index = _find_option_index(tokens, ("-j", "--jump"))
    return tokens[index + 1] if index is not None else None


def _split_to_destination(value: str) -> tuple[str, str]:
    host, sep, port = value.partition(":")
    if sep and re.fullmatch(r"\d+(?:-\d+)?", port):
        return host, ":" + port
    return value, ""


def _split_destination_cidr(value: str) -> tuple[str, str]:
    host, sep, prefix = value.partition("/")
    if sep and prefix.isdigit():
        return host, "/" + prefix
    return value, ""


def _is_az_dport(value: str) -> bool:
    return value.isdigit() and int(value) in AZ_PROXY_DPORTS


def _proxy_dnat_dest_index(tokens: list[str]) -> int | None:
    if len(tokens) < 4 or tokens[1] != "PREROUTING":
        return None
    if _jump_target(tokens) != "DNAT":
        return None
    dport_index = _find_option_index(tokens, ("--dport", "--dports"))
    if dport_index is None or not _is_az_dport(tokens[dport_index + 1]):
        return None
    dest_index = _find_option_index(tokens, ("--to-destination",))
    if dest_index is None:
        return None
    host, _suffix = _split_to_destination(tokens[dest_index + 1])
    if not _is_ipv4_literal(host):
        return None
    return dest_index


def _proxy_snat_dest_index(tokens: list[str]) -> int | None:
    if len(tokens) < 4 or tokens[1] != "POSTROUTING":
        return None
    if _jump_target(tokens) != "SNAT":
        return None
    dest_index = _find_option_index(tokens, ("-d", "--destination"))
    if dest_index is None:
        return None
    host, _suffix = _split_destination_cidr(tokens[dest_index + 1])
    if not _is_ipv4_literal(host):
        return None
    return dest_index


def detect_proxy_destination(rules_text: str) -> str | None:
    """Return DESTINATION IPv4 from AZ DNAT rules, else from SNAT -d, else None."""
    dnat_ips: list[str] = []
    snat_ips: list[str] = []
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        dnat_index = _proxy_dnat_dest_index(tokens)
        if dnat_index is not None:
            host, _suffix = _split_to_destination(tokens[dnat_index + 1])
            dnat_ips.append(host)
            continue
        snat_index = _proxy_snat_dest_index(tokens)
        if snat_index is not None:
            host, _suffix = _split_destination_cidr(tokens[snat_index + 1])
            snat_ips.append(host)
    if dnat_ips:
        return dnat_ips[0]
    if snat_ips:
        return snat_ips[0]
    return None


def is_proxy_installed(rules_text: str) -> bool:
    """True if AZ-port PREROUTING DNAT or POSTROUTING SNAT rules are present."""
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        if _proxy_dnat_dest_index(tokens) is not None:
            return True
        if _proxy_snat_dest_index(tokens) is not None:
            return True
    return False


def _ipv4_in_line(line: str, ip: str) -> bool:
    """True if ``ip`` appears as a full IPv4 token (not a prefix of another IP)."""
    return bool(re.search(rf"(?<!\d){re.escape(ip)}(?!\d)", line))


def _quote_token(token: str) -> str:
    if token and not any(ch.isspace() or ch in '"\\' for ch in token):
        return token
    escaped = token.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_rule_tokens(tokens: list[str]) -> str:
    return " ".join(_quote_token(token) for token in tokens)


def _rewritten_tokens(tokens: list[str], old: str, new: str) -> list[str] | None:
    dnat_index = _proxy_dnat_dest_index(tokens)
    if dnat_index is not None:
        host, suffix = _split_to_destination(tokens[dnat_index + 1])
        if host != old:
            return None
        updated = list(tokens)
        updated[dnat_index + 1] = new + suffix
        return updated
    snat_index = _proxy_snat_dest_index(tokens)
    if snat_index is not None:
        host, suffix = _split_destination_cidr(tokens[snat_index + 1])
        if host != old:
            return None
        updated = list(tokens)
        updated[snat_index + 1] = new + suffix
        return updated
    return None


def rewrite_destination_rules(rules_text: str, old_ip: str, new_ip: str) -> str:
    """Return iptables-save-like text with proxy DESTINATION rules replaced by new_ip."""
    old = _parse_ipv4(old_ip)
    new = _parse_ipv4(new_ip)
    if old == new:
        return rules_text

    out: list[str] = []
    for raw in rules_text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("-A "):
            tokens = _tokenize_rule(stripped)
            if tokens is not None:
                updated = _rewritten_tokens(tokens, old, new)
                if updated is not None:
                    out.append(_format_rule_tokens(updated))
                    continue
        out.append(raw)
    return "\n".join(out) + ("\n" if rules_text.endswith("\n") else "")


class IptablesStep(list):
    """One plan argv with the exact command that restores the previous rule state."""

    def __init__(self, argv: Iterable[str], *, rollback_argv: Iterable[str] | None = None):
        super().__init__(argv)
        self.rollback_argv = list(rollback_argv) if rollback_argv is not None else None


def plan_destination_rewrite(rules_text: str, old_ip: str, new_ip: str) -> list[list[str]]:
    """Build position-preserving ``iptables -R`` steps for proxy DESTINATION rules.

    Agent runtime executes these via subprocess; unit tests assert shape only.
    """
    old = _parse_ipv4(old_ip)
    new = _parse_ipv4(new_ip)
    if old == new:
        raise ValueError("Новый DESTINATION совпадает с текущим")

    plan: list[list[str]] = []
    chain_numbers: dict[str, int] = {}
    for line in _iter_rule_lines(rules_text):
        tokens = _tokenize_rule(line)
        if tokens is None:
            continue
        chain = tokens[1]
        rule_number = chain_numbers.get(chain, 0) + 1
        chain_numbers[chain] = rule_number
        updated = _rewritten_tokens(tokens, old, new)
        if updated is None:
            continue
        prefix = ["iptables", "-w", "-t", "nat", "-R", chain, str(rule_number)]
        plan.append(
            IptablesStep(
                [*prefix, *updated[2:]],
                rollback_argv=[*prefix, *tokens[2:]],
            )
        )
    return plan


def invert_iptables_argv(argv: list[str]) -> list[str]:
    """Flip ``-D`` ↔ ``-A`` for rollback of a successful step."""
    out = list(argv)
    for i, tok in enumerate(out):
        if tok == "-D":
            out[i] = "-A"
            return out
        if tok == "-A":
            out[i] = "-D"
            return out
    raise ValueError(f"Нет -A/-D в команде: {argv}")


class IptablesApplyError(RuntimeError):
    """Raised when a plan step fails (after best-effort rollback of prior steps)."""

    def __init__(self, message: str, *, rollback_errors: list[str] | None = None):
        super().__init__(message)
        self.rollback_errors = rollback_errors or []


def apply_iptables_plan(
    plan: list[list[str]],
    *,
    runner=None,
    timeout: float = 30,
) -> None:
    """Execute a plan; on mid-plan failure, best-effort rollback of applied steps.

    Steps carrying ``rollback_argv`` (``-R`` replacements) restore their original rule at the
    same position; plain ``-D``/``-A`` steps roll back via ``invert_iptables_argv`` in reverse.
    ``runner`` defaults to ``subprocess.run`` (injectable for tests).
    """
    import subprocess as _subprocess

    run = runner or _subprocess.run
    applied: list[list[str]] = []

    for argv in plan:
        try:
            proc = run(argv, check=False, capture_output=True, text=True, timeout=timeout)
        except (FileNotFoundError, _subprocess.TimeoutExpired) as exc:
            _rollback_applied(applied, run=run, timeout=timeout)
            raise IptablesApplyError(f"iptables недоступен: {exc}") from exc

        rc = getattr(proc, "returncode", 0)
        if rc != 0:
            err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "").strip()
            err = err or f"exit {rc}"
            rollback_errors = _rollback_applied(applied, run=run, timeout=timeout)
            raise IptablesApplyError(
                f"Не удалось применить iptables ({' '.join(argv)}): {err}",
                rollback_errors=rollback_errors,
            )
        applied.append(argv)


def _rollback_applied(
    applied: list[list[str]],
    *,
    run,
    timeout: float,
) -> list[str]:
    """Best-effort reverse of successful steps. Returns non-fatal rollback error strings."""
    import subprocess as _subprocess

    errors: list[str] = []
    for argv in reversed(applied):
        rollback_argv = getattr(argv, "rollback_argv", None)
        if rollback_argv is not None:
            inv = list(rollback_argv)
        else:
            try:
                inv = invert_iptables_argv(argv)
            except ValueError as exc:
                errors.append(str(exc))
                continue
        try:
            proc = run(inv, check=False, capture_output=True, text=True, timeout=timeout)
        except (FileNotFoundError, _subprocess.TimeoutExpired) as exc:
            errors.append(f"{' '.join(inv)}: {exc}")
            continue
        if getattr(proc, "returncode", 0) != 0:
            err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "").strip()
            errors.append(f"{' '.join(inv)}: {err or proc.returncode}")
    return errors
