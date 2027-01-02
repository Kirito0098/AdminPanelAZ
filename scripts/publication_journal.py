"""Журнал публикации: одна атомарная запись до изменения, без исполнения данных из снимка."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

KEYS = set(
    b"DOMAIN PORTAL_DOMAIN PUBLISH_MODE BACKEND_HOST BACKEND_PORT ACCESS_PATH BEHIND_NGINX "
    b"HTTPS_PUBLIC_PORT HTTP_ACME_PORT TRUSTED_PROXY_IPS FORWARDED_ALLOW_IPS REFRESH_TOKEN_COOKIE_SECURE "
    b"ENFORCE_HTTPS USE_HTTPS SSL_CERT SSL_KEY CORS_ORIGINS".split()
)


def atomic(path, data, mode=0o600, uid=-1, gid=-1):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            os.fchown(stream.fileno(), uid, gid)
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def remember(state, path, follow=False):
    if not path.is_absolute():
        raise ValueError("Нужен абсолютный путь")
    if follow:
        path = path.resolve()
    files = state["files"]
    if str(path) in files:
        return
    try:
        info = path.lstat()
    except FileNotFoundError:
        files[str(path)] = None
        return
    if stat.S_ISLNK(info.st_mode):
        files[str(path)] = {"link": os.readlink(path)}
    elif stat.S_ISREG(info.st_mode):
        files[str(path)] = {
            "data": base64.b64encode(path.read_bytes()).decode(),
            "mode": stat.S_IMODE(info.st_mode),
            "uid": info.st_uid,
            "gid": info.st_gid,
        }
    else:
        raise ValueError(f"Необычный тип файла: {path}")


def restore_file(path, entry):
    if entry is None:
        path.unlink(missing_ok=True)
    elif "link" in entry:
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            tmp = Path(temp) / "link"
            tmp.symlink_to(entry["link"])
            os.replace(tmp, path)
    else:
        atomic(path, base64.b64decode(entry["data"], validate=True), entry["mode"], entry["uid"], entry["gid"])


def env_lines(path, publication):
    return b"".join(
        line for line in path.read_bytes().splitlines(keepends=True)
        if (line.partition(b"=")[0] in KEYS) == publication
    )


def run(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True, text=True).stdout


def nginx_state():
    if not shutil.which("nginx"):
        return False, False
    active = subprocess.run(["systemctl", "is-active", "nginx"], check=False, capture_output=True, text=True)
    enabled = subprocess.run(["systemctl", "is-enabled", "nginx"], check=False, capture_output=True, text=True)
    if active.returncode and active.stdout.strip() not in ("inactive", "failed"):
        raise ValueError("Не удалось определить состояние nginx")
    if enabled.returncode and enabled.stdout.strip() != "disabled":
        raise ValueError("Не удалось определить автозапуск nginx")
    return not active.returncode, not enabled.returncode


def restore_nginx(state):
    active, enabled = nginx_state()
    was_active, was_enabled = state["nginx"]
    if was_active:
        run("nginx", "-t")
    if enabled != was_enabled:
        run("systemctl", "enable" if was_enabled else "disable", "nginx")
    if was_active:
        run("systemctl", "reload" if active else "start", "nginx")
    elif active:
        run("systemctl", "stop", "nginx")


# Только точные правила firewall_iptables_{open,close}_port, без цепочек VPN, Docker и fail2ban.
INPUT = re.compile(
    r"-A INPUT (?P<local>! -s 127\.0\.0\.1(?:/32)? )?-p tcp (?:-m tcp )?--dport (\d+) -j (ACCEPT|DROP)"
)


def input_rule(line, ports):
    match = INPUT.fullmatch(line)
    return match and match[2] in ports and (not match[1] or match[3] == "DROP")


def iptables_rules(table, chain):
    prefix = f"-A {chain} "
    return [line for line in run("iptables", "-t", table, "-S", chain).splitlines() if line.startswith(prefix)]


def restore_rules(table, chain, saved, selected):
    current = iptables_rules(table, chain)
    changes = ["-D " + line[3:] for line in current if selected(line)]
    length = len(current) - len(changes)
    for pos, line in saved:
        length += 1
        changes.append(f"-I {chain} {min(pos, length)} {line[len(chain) + 4:]}")
    if changes:
        run("iptables-restore", "--noflush", data="\n".join([f"*{table}", *changes, "COMMIT", ""]))


# UFW хранит правила и комментарии блоками. Не заменяем user.rules целиком:
# во время ожидания подтверждения оператор мог добавить другие правила.
def ufw_blocks(path):
    text = path.read_text()
    head, sep, body = text.partition("### RULES ###")
    body, end, tail = body.partition("### END RULES ###")
    if not sep or not end:
        raise ValueError(f"Неизвестный формат UFW: {path}")
    prefix, *blocks = re.split(r"(?m)(?=^### tuple ### )", body)
    return head + sep + prefix, blocks, end + tail


def ufw_rule(block, ports):
    match = re.match(r"### tuple ### (?:allow|deny) tcp (\d+) (?:0\.0\.0\.0/0|::/0) any (?:0\.0\.0\.0/0|::/0) in(?:\s|$)", block)
    return match and match[1] in ports


def firewall(state, tool, ports):
    if not ports or not all(p.isdecimal() and 0 < int(p) <= 65535 for p in ports):
        raise ValueError("Недопустимый порт")
    fw = state.setdefault("firewall", {"tool": tool, "ports": [], "rules": {}})
    if fw["tool"] != tool:
        raise ValueError("Сменился firewall")
    new = set(ports) - set(fw["ports"])
    if not new:
        return
    if tool == "iptables":
        sources = {"INPUT": iptables_rules("filter", "INPUT")}
        match = input_rule
    elif tool == "ufw":
        root = Path(os.environ.get("APAZ_UFW_DIR", "/etc/ufw"))
        sources = {str(path.resolve()): ufw_blocks(path)[1] for path in (root / "user.rules", root / "user6.rules")}
        match = ufw_rule
    else:
        raise ValueError("Неизвестный firewall")
    for key, lines in sources.items():
        saved = fw["rules"].setdefault(key, [])
        saved.extend((i, line) for i, line in enumerate(lines, 1) if match(line, new))
        saved.sort()
    fw["ports"].extend(new)


def restore_firewall(fw):
    ports = fw["ports"]
    if fw["tool"] == "iptables":
        restore_rules("filter", "INPUT", fw["rules"]["INPUT"], lambda line: input_rule(line, ports))
        return
    for name, saved in fw["rules"].items():
        path = Path(name)
        info = path.stat()
        head, blocks, tail = ufw_blocks(path)
        blocks = [block for block in blocks if not ufw_rule(block, ports)]
        for pos, block in saved:
            blocks.insert(pos - 1, block)
        atomic(path, (head + "".join(blocks) + tail).encode(), stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)
    run("ufw", "reload")


def rollback(state):
    # Ошибка одного шага не должна лишить панель прежнего адреса или оставить NAT снятым.
    errors = []

    def attempt(fn, *args):
        try:
            fn(*args)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            errors.append(str(exc))

    if state.get("nat"):
        rules = state["nat"]
        attempt(restore_rules, "nat", "PREROUTING", rules, lambda line: any(line == item[1] for item in rules))
    for name, entry in reversed(list(state["files"].items())):
        attempt(restore_file, Path(name), entry)
    env = Path(state["env"])
    info = env.stat()
    other = env_lines(env, False)
    if other and not other.endswith(b"\n"):
        other += b"\n"
    attempt(atomic, env, other + base64.b64decode(state["keys"]), 0o600, info.st_uid, info.st_gid)
    if "firewall" in state:
        attempt(restore_firewall, state["firewall"])
    attempt(restore_nginx, state)
    if errors:
        raise ValueError("; ".join(errors))


def journal(directory, action, *args):
    manifest = directory / "host.json"
    env = Path(os.environ["ENV_FILE"]).resolve(strict=True)
    if manifest.is_symlink():
        raise ValueError("Ссылка вместо журнала")
    if action == "prepare" and not manifest.exists():
        state = {
            "status": "prepare", "env": str(env), "nginx": nginx_state(), "files": {},
            "keys": base64.b64encode(env_lines(env, True)).decode(),
        }
    else:
        state = json.loads(manifest.read_bytes())
        if state["status"] == action and action in ("commit", "rollback"):
            return
        if state["status"] != "prepare" or state["env"] != str(env):
            raise ValueError("Журнал закрыт или принадлежит другой установке")
    if action in ("file", "contents"):
        for name in args:
            remember(state, Path(name), action == "contents")
    elif action == "firewall":
        firewall(state, args[0], args[1:])
    elif action == "nat":
        state["nat"] = [[int(pos), "-A PREROUTING " + line] for pos, line in (arg.split(" ", 1) for arg in args)]
    elif action in ("commit", "rollback"):
        if action == "rollback":
            rollback(state)
        elif state.get("nat"):
            raise ValueError("Не возвращены правила NAT")
        elif state.get("firewall", {}).get("tool") == "iptables":
            # Не сохранять временные правила на диск до подтверждения.
            if shutil.which("netfilter-persistent"):
                run("netfilter-persistent", "save")
            elif Path("/etc/iptables").is_dir():
                atomic(Path("/etc/iptables/rules.v4"), run("iptables-save").encode())
        state = {"status": action}
    elif action == "check":
        if state.get("nat"):
            raise ValueError("Не возвращены правила NAT")
        return
    elif action != "prepare":
        raise ValueError("Неизвестная команда")
    atomic(manifest, json.dumps(state).encode())


def main():
    directory = Path(os.environ["APAZ_PUBLISH_JOURNAL"])
    if not directory.is_absolute() or directory.resolve() != directory:
        raise ValueError("Нужен абсолютный каталог журнала без ссылок")
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("Неверный владелец или права журнала")
        fcntl.flock(fd, fcntl.LOCK_EX)
        journal(directory, *sys.argv[1:])
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"[publication-journal] ОШИБКА: {error}")
