import subprocess

from app.services.panel_port_firewall import CHAIN_V4, COMMENT_JUMP_V4, IPSET_ALLOW_V4, PanelPortFirewall


def test_sync_fails_without_drop_when_allow_rule_not_added(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args: list[str]) -> tuple[bool, str]:
        calls.append(args)
        if args[:3] == ["iptables", "-A", CHAIN_V4] and args[-1] == "RETURN":
            return False, "iptables: Resource temporarily unavailable"
        if args[:2] == ["iptables", "-C"]:
            return False, ""
        return True, ""

    monkeypatch.setattr(PanelPortFirewall, "_run_command", staticmethod(fake_run))
    fw = PanelPortFirewall(firewall_enabled=True, dry_run=False)

    assert fw.sync(["203.0.113.5"], port=8000) is False
    assert ["iptables", "-A", CHAIN_V4, "-j", "DROP"] not in calls
    assert not any(c[:3] == ["iptables", "-I", "INPUT"] for c in calls)


def test_disable_keeps_ipset_when_jump_not_removed(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args: list[str]) -> tuple[bool, str]:
        calls.append(args)
        if args == ["iptables", "-S", "INPUT"]:
            return True, f"-A INPUT -p tcp --dport 8000 -m comment --comment {COMMENT_JUMP_V4} -j {CHAIN_V4}"
        if args[:3] == ["iptables", "-D", "INPUT"]:
            return False, "iptables: Resource temporarily unavailable"
        return True, ""

    monkeypatch.setattr(PanelPortFirewall, "_run_command", staticmethod(fake_run))
    fw = PanelPortFirewall(firewall_enabled=True, dry_run=False)

    assert fw.disable(port=8000) is False
    assert ["ipset", "flush", IPSET_ALLOW_V4] not in calls


def test_disable_removes_existing_jump_before_emptying_allow_list(monkeypatch):
    jump = f"-A INPUT -p tcp -m tcp --dport 8000 -m comment --comment {COMMENT_JUMP_V4} -j {CHAIN_V4}"
    rules = [jump]
    calls: list[list[str]] = []

    def fake_subprocess(args, **_kwargs):
        cmd = [part for part in args if part not in ("-w", "5")]
        calls.append(cmd)
        stdout = ""
        if cmd == ["iptables", "-S", "INPUT"]:
            stdout = "\n".join(["-P INPUT ACCEPT", *rules]) + "\n"
        elif cmd[:3] == ["iptables", "-D", "INPUT"]:
            rules.remove("-A INPUT " + " ".join(cmd[3:]))
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_subprocess)

    assert PanelPortFirewall(firewall_enabled=True, dry_run=False).disable(port=8000) is True
    assert rules == []
    deleted_at = next(i for i, c in enumerate(calls) if c[:3] == ["iptables", "-D", "INPUT"])
    assert deleted_at < calls.index(["ipset", "flush", IPSET_ALLOW_V4])


def test_server_itself_is_never_dropped(monkeypatch):
    """Health checks after an update or a reinstall come over loopback."""
    calls: list[list[str]] = []
    monkeypatch.setattr(PanelPortFirewall, "_run_command", staticmethod(lambda args: (calls.append(args) or True, "")))
    assert PanelPortFirewall(firewall_enabled=True, dry_run=False).sync(["203.0.113.5"], port=8000) is True
    rules = [call for call in calls if call[:3] == ["iptables", "-A", CHAIN_V4]]
    assert rules[0][3:] == ["-i", "lo", "-j", "RETURN"]
    assert rules[-1][3:] == ["-j", "DROP"]
