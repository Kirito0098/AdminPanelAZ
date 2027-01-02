"""Диагностика запуска панели: systemd, файлы, порт, HTTP, nginx."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Literal

from app.services.firewall_tools_check import apt_install_hint, check_firewall_tools
from app.services.nginx_default_deny import (
    DefaultDenyResult,
    is_nginx_publish_mode,
    run_default_deny_script,
    script_path as default_deny_script_path,
)

Status = Literal["ok", "warn", "fail"]
DiagnosticStep = Literal["systemd", "files", "https", "port", "http", "nginx", "firewall"]
RunCategory = Literal["systemd", "files", "https", "port", "http", "nginx", "firewall", "summary"]
RunCmd = Callable[[list[str], float], subprocess.CompletedProcess]

RUNBOOK_STEPS: list[dict[str, str]] = [
    {
        "id": "systemd",
        "title": "Systemd сервис",
        "description": "Unit-файл, автозагрузка, состояние и journal",
    },
    {
        "id": "files",
        "title": "Файлы проекта",
        "description": ".env, база данных, venv и скрипты запуска",
    },
    {
        "id": "https",
        "title": "HTTPS и домен",
        "description": "BEHIND_NGINX, ENFORCE_HTTPS и DOMAIN в .env",
    },
    {
        "id": "port",
        "title": "Порт backend",
        "description": "Слушает ли uvicorn BACKEND_PORT",
    },
    {
        "id": "http",
        "title": "Доступность панели",
        "description": (
            "Проверяет, отвечает ли панель. За Nginx — через ваш домен по HTTPS; "
            "без Nginx — напрямую на localhost"
        ),
    },
    {
        "id": "nginx",
        "title": "Nginx reverse-proxy",
        "description": "Конфиг, proxy_pass и nginx -t",
    },
    {
        "id": "firewall",
        "title": "Firewall tools",
        "description": "iptables и ipset для защиты панели",
    },
    {
        "id": "summary",
        "title": "Итог",
        "description": "Сводка и рекомендуемые команды",
    },
]


@dataclass
class CheckResult:
    status: Status
    title: str
    detail: str = ""
    hint_ru: str = ""
    category: RunCategory = "summary"
    check_id: str = ""
    action: dict[str, str] | None = None


@dataclass
class DiagnosticsContext:
    install_dir: str
    service_name: str = "adminpanelaz"
    venv_path: str | None = None

    def backend_dir(self) -> str:
        return os.path.join(self.install_dir, "backend")

    def resolved_venv(self) -> str:
        if self.venv_path:
            return self.venv_path
        return os.path.join(self.backend_dir(), ".venv")


@dataclass
class DiagnosticsReport:
    results: list[CheckResult] = field(default_factory=list)
    recommended_commands: list[str] = field(default_factory=list)
    selected_steps: frozenset[DiagnosticStep] | None = None
    _current_category: RunCategory = field(default="summary", repr=False, compare=False)
    step_times_ms: dict[str, float] = field(default_factory=dict, compare=False)

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.status == "ok")

    @property
    def warn_count(self) -> int:
        return sum(1 for r in self.results if r.status == "warn")

    @property
    def fail_count(self) -> int:
        return sum(1 for r in self.results if r.status == "fail")

    def has_failures(self) -> bool:
        return self.fail_count > 0


# regex → подсказка (Debian/Ubuntu); {port} подставляется из контекста вызова
ERROR_HINTS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"Address already in use", re.I),
        "Порт {port} занят другим процессом. Проверка: ss -tlnp | grep ':{port}'",
    ),
    (
        re.compile(r"(ModuleNotFoundError|ImportError)", re.I),
        "Не хватает Python-зависимостей. Установите: venv/bin/pip install -r requirements.txt",
    ),
    (
        re.compile(r"Permission denied", re.I),
        "Нет прав на backend/.env, data/adminpanel.db или каталог WorkingDirectory. "
        "Проверьте владельца и chmod/chown.",
    ),
    (
        re.compile(r"No such file.*(cert|key|ssl|\.pem)", re.I),
        "Файлы SSL не найдены. Настройте nginx/Let's Encrypt (scripts/nginx-setup.sh) или проверьте DOMAIN.",
    ),
    (
        re.compile(r"status=203/EXEC", re.I),
        "Исполняемый файл не найден (часто scripts/systemd-exec-panel.sh или backend/.venv/bin/uvicorn). Пересоздайте venv.",
    ),
    (
        re.compile(r"(OOM|Out of memory|Killed process|killed)", re.I),
        "Нехватка RAM. Уменьшите UVICORN_WORKERS или добавьте swap.",
    ),
    (
        re.compile(r"(Failed to bind|Can't connect|Connection refused)", re.I),
        "Проблема BACKEND_HOST/BACKEND_PORT или firewall. Проверьте backend/.env: ufw status",
    ),
]


def decode_journal_line(line: str, *, app_port: str = "8000") -> str | None:
    """Возвращает подсказку по строке journal, если распознана ошибка."""
    text = (line or "").strip()
    if not text:
        return None
    for pattern, hint in ERROR_HINTS:
        if pattern.search(text):
            return hint.format(port=app_port)
    return None


def _default_run_cmd(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _read_env_file(env_path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if not os.path.isfile(env_path):
        return values
    with open(env_path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _env_bool(value: str | None) -> bool:
    return (value or "").lower() in ("1", "true", "yes", "on")


@contextmanager
def _timed_step(report: DiagnosticsReport, category: RunCategory) -> Iterator[None]:
    report._current_category = category
    start = perf_counter_ns()
    yield
    report.step_times_ms[category] = round((perf_counter_ns() - start) / 1_000_000, 3)


def _append_result(report: DiagnosticsReport, result: CheckResult) -> None:
    result.category = report._current_category
    report.results.append(result)


def resolve_diagnostics_context(
    *,
    install_dir: str | None = None,
    service_name: str | None = None,
    venv_path: str | None = None,
) -> DiagnosticsContext:
    from pathlib import Path

    from app.config import get_settings

    app_root = Path(__file__).resolve().parents[2]
    resolved_install = install_dir or os.environ.get("INSTALL_DIR") or str(app_root.parent)
    settings = get_settings()
    raw_service = service_name or os.environ.get("SERVICE_NAME") or settings.admin_panel_az_service_name
    resolved_service = raw_service.removesuffix(".service")
    resolved_venv = (
        venv_path
        or os.environ.get("VENV_PATH")
        or os.path.join(resolved_install, "backend", ".venv")
    )
    return DiagnosticsContext(
        install_dir=resolved_install,
        service_name=resolved_service,
        venv_path=resolved_venv,
    )


def _step_status(results: list[CheckResult]) -> Status:
    if any(r.status == "fail" for r in results):
        return "fail"
    if any(r.status == "warn" for r in results):
        return "warn"
    if results:
        return "ok"
    return "ok"


def check_result_to_dict(result: CheckResult) -> dict[str, object]:
    payload: dict[str, object] = {
        "status": result.status,
        "title": result.title,
        "category": result.category,
    }
    if result.check_id:
        payload["id"] = result.check_id
    if result.detail:
        payload["detail"] = result.detail
    if result.hint_ru:
        payload["hint_ru"] = result.hint_ru
    if result.action:
        payload["action"] = dict(result.action)
    return payload


def report_to_dict(report: DiagnosticsReport, ctx: DiagnosticsContext) -> dict:
    by_category: dict[str, list[CheckResult]] = {step["id"]: [] for step in RUNBOOK_STEPS}
    for result in report.results:
        by_category.setdefault(result.category, []).append(result)

    steps = []
    for step_def in RUNBOOK_STEPS:
        step_id = step_def["id"]
        if report.selected_steps is not None and step_id != "summary" and step_id not in report.selected_steps:
            continue
        step_results = by_category.get(step_id, [])
        steps.append(
            {
                **step_def,
                "duration_ms": report.step_times_ms.get(step_id),
                "status": _step_status(step_results),
                "checks": [check_result_to_dict(r) for r in step_results],
            }
        )

    return {
        "success": not report.has_failures(),
        "install_dir": ctx.install_dir,
        "service_name": ctx.service_name,
        "summary": {
            "ok": report.ok_count,
            "warn": report.warn_count,
            "fail": report.fail_count,
            "has_failures": report.has_failures(),
        },
        "steps": steps,
        "results": [check_result_to_dict(r) for r in report.results],
        "recommended_commands": list(report.recommended_commands),
    }


def _check_systemd(
    ctx: DiagnosticsContext,
    env: dict[str, str],
    report: DiagnosticsReport,
    run_cmd: RunCmd,
) -> None:
    unit_path = f"/etc/systemd/system/{ctx.service_name}.service"
    app_port = env.get("BACKEND_PORT", env.get("APP_PORT", "8000"))

    if os.path.isfile(unit_path):
        _append_result(
            report,
            CheckResult("ok", f"Unit-файл {ctx.service_name}.service найден"),
        )
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                f"Unit-файл {ctx.service_name}.service не найден",
                detail=unit_path,
                hint_ru="Переустановите панель или создайте unit через install.",
            ),
        )
        report.recommended_commands.append(
            f"journalctl -u {ctx.service_name} -n 50 --no-pager"
        )
        return

    enabled = run_cmd(["systemctl", "is-enabled", ctx.service_name], 5.0)
    enabled_out = (enabled.stdout or enabled.stderr or "").strip()
    if enabled.returncode == 0 and enabled_out in ("enabled", "enabled-runtime"):
        _append_result(report, CheckResult("ok", "Сервис включён в автозагрузку (enabled)"))
    else:
        _append_result(
            report,
            CheckResult(
                "warn",
                "Сервис не в автозагрузке",
                detail=enabled_out or f"exit {enabled.returncode}",
                hint_ru=f"systemctl enable {ctx.service_name}",
            ),
        )

    active = run_cmd(["systemctl", "is-active", ctx.service_name], 5.0)
    active_out = (active.stdout or "").strip()
    if active.returncode == 0 and active_out == "active":
        _append_result(report, CheckResult("ok", f"Сервис {ctx.service_name} запущен (active)"))
    else:
        detail = (active.stderr or active.stdout or "").strip() or f"состояние: {active_out}"
        _append_result(
            report,
            CheckResult(
                "fail",
                f"Сервис {ctx.service_name} не запущен",
                detail=detail,
                hint_ru=f"systemctl restart {ctx.service_name}",
            ),
        )
        report.recommended_commands.append(f"systemctl restart {ctx.service_name}")

    unit_cat = run_cmd(["systemctl", "cat", ctx.service_name], 5.0)
    unit_text = (unit_cat.stdout or "") + (unit_cat.stderr or "")
    if "start.sh" in unit_text or "start_node_agent.sh" in unit_text:
        if "systemd-exec-panel.sh" not in unit_text and "systemd-exec-node.sh" not in unit_text:
            _append_result(
                report,
                CheckResult(
                    "warn",
                    "Unit всё ещё ссылается на legacy start.sh",
                    detail="После 2.19 ExecStart должен быть scripts/systemd-exec-*.sh",
                    hint_ru="sudo bash scripts/refresh-systemd-units.sh && systemctl restart "
                    + ctx.service_name,
                ),
            )
            report.recommended_commands.append(
                f"bash {ctx.install_dir}/scripts/refresh-systemd-units.sh"
            )
    elif "systemd-exec-panel.sh" in unit_text or "systemd-exec-node.sh" in unit_text:
        _append_result(
            report,
            CheckResult("ok", "ExecStart указывает на systemd-exec-*.sh"),
        )

    journal = run_cmd(
        ["journalctl", "-u", ctx.service_name, "-n", "30", "--no-pager", "-o", "cat"],
        10.0,
    )
    journal_text = (journal.stdout or "") + (journal.stderr or "")
    decoded_hints: list[str] = []
    for line in journal_text.splitlines():
        hint = decode_journal_line(line, app_port=app_port)
        if hint and hint not in decoded_hints:
            decoded_hints.append(hint)

    if decoded_hints:
        _append_result(
            report,
            CheckResult(
                "warn" if active_out == "active" else "fail",
                "Расшифровка последних строк journal",
                detail="; ".join(decoded_hints[:3]),
                hint_ru=decoded_hints[0],
            ),
        )
    elif journal_text.strip():
        _append_result(
            report,
            CheckResult("ok", "Журнал systemd прочитан (последние 30 строк)"),
        )


def _check_project_files(ctx: DiagnosticsContext, report: DiagnosticsReport) -> dict[str, str]:
    install = ctx.install_dir
    backend = ctx.backend_dir()
    env_path = os.path.join(backend, ".env")
    db_path = os.path.join(backend, "data", "adminpanel.db")
    uvicorn_bin = os.path.join(ctx.resolved_venv(), "bin", "uvicorn")
    panel_unit = os.path.join(install, "systemd", "adminpanelaz.service")
    panel_exec = os.path.join(install, "scripts", "systemd-exec-panel.sh")
    main_py = os.path.join(backend, "app", "main.py")
    env: dict[str, str] = {}

    if os.path.isfile(env_path):
        _append_result(report, CheckResult("ok", "backend/.env найден"))
        env = _read_env_file(env_path)
        if env.get("SECRET_KEY"):
            _append_result(report, CheckResult("ok", "SECRET_KEY задан в .env"))
        else:
            _append_result(
                report,
                CheckResult(
                    "fail",
                    "SECRET_KEY не задан в .env",
                    hint_ru="Добавьте SECRET_KEY=... в backend/.env (openssl rand -hex 32).",
                ),
            )
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "backend/.env не найден",
                detail=env_path,
                hint_ru="Создайте .env при установке или скопируйте из резервной копии.",
            ),
        )

    if os.path.isfile(db_path):
        _append_result(report, CheckResult("ok", "База adminpanel.db найдена"))
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "База backend/data/adminpanel.db не найдена",
                detail=db_path,
                hint_ru="Запустите панель для инициализации БД или восстановите из бэкапа.",
            ),
        )

    if os.path.isfile(uvicorn_bin) and os.access(uvicorn_bin, os.X_OK):
        _append_result(report, CheckResult("ok", "backend/.venv/bin/uvicorn доступен"))
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "backend/.venv/bin/uvicorn не найден или не исполняемый",
                detail=uvicorn_bin,
                hint_ru="cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt",
            ),
        )

    if os.path.isfile(panel_unit) and os.path.isfile(panel_exec) and os.access(panel_exec, os.X_OK):
        _append_result(report, CheckResult("ok", "systemd unit и systemd-exec-panel.sh найдены"))
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "systemd unit или systemd-exec-panel.sh не найдены",
                detail=f"{panel_unit}; {panel_exec}",
                hint_ru="Проверьте целостность репозитория (systemd/*.service, scripts/systemd-exec-*.sh).",
            ),
        )

    if os.path.isfile(main_py):
        _append_result(report, CheckResult("ok", "backend/app/main.py найден"))
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "backend/app/main.py не найден",
                detail=main_py,
            ),
        )

    return env


def _check_https(env: dict[str, str], report: DiagnosticsReport) -> None:
    behind_nginx = _env_bool(env.get("BEHIND_NGINX"))
    enforce_https = _env_bool(env.get("ENFORCE_HTTPS"))
    domain = (env.get("DOMAIN") or "").strip()

    if not behind_nginx and not enforce_https:
        _append_result(
            report,
            CheckResult("ok", "Публикация через nginx не включена (BEHIND_NGINX не true)"),
        )
        return

    if domain:
        _append_result(report, CheckResult("ok", f"DOMAIN задан: {domain}"))
    else:
        _append_result(
            report,
            CheckResult(
                "warn",
                "BEHIND_NGINX/ENFORCE_HTTPS без DOMAIN",
                hint_ru="Задайте DOMAIN в backend/.env (scripts/nginx-setup.sh).",
            ),
        )


def _parse_ss_listeners(ss_output: str, port: str) -> list[str]:
    listeners: list[str] = []
    port_marker = f":{port}"
    for line in ss_output.splitlines():
        if port_marker not in line:
            continue
        listeners.append(line.strip())
    return listeners


def _check_port(
    env: dict[str, str],
    report: DiagnosticsReport,
    run_cmd: RunCmd,
) -> None:
    app_port = env.get("BACKEND_PORT", env.get("APP_PORT", "8000"))
    bind = env.get("BIND", "0.0.0.0")

    ss = run_cmd(["ss", "-tlnp"], 5.0)
    if ss.returncode != 0:
        _append_result(
            report,
            CheckResult(
                "warn",
                "Не удалось выполнить ss -tlnp",
                detail=(ss.stderr or ss.stdout or "").strip(),
                hint_ru="Установите iproute2: apt install iproute2",
            ),
        )
        return

    listeners = _parse_ss_listeners(ss.stdout or "", app_port)
    if not listeners:
        _append_result(
            report,
            CheckResult(
                "fail",
                f"Порт {app_port} не слушается",
                detail=f"BIND={bind}",
                hint_ru=(
                    f"Запустите сервис: systemctl restart adminpanelaz. "
                    f"Проверка: ss -tlnp | grep ':{app_port}'"
                ),
            ),
        )
        return

    uvicorn_lines = [ln for ln in listeners if re.search(r"uvicorn|python", ln, re.I)]
    foreign_lines = [ln for ln in listeners if ln not in uvicorn_lines]

    if uvicorn_lines:
        _append_result(
            report,
            CheckResult(
                "ok",
                f"Порт {app_port} слушает uvicorn",
                detail=uvicorn_lines[0][:200],
            ),
        )
    elif listeners:
        _append_result(
            report,
            CheckResult(
                "fail",
                f"Порт {app_port} занят другим процессом",
                detail=listeners[0][:200],
                hint_ru=(
                    f"Измените BACKEND_PORT в backend/.env или остановите чужой процесс. "
                    f"ss -tlnp | grep ':{app_port}'"
                ),
            ),
        )
        report.recommended_commands.append(f"ss -tlnp | grep ':{app_port}'")

    if foreign_lines and uvicorn_lines:
        _append_result(
            report,
            CheckResult("warn", "На порту несколько слушателей", detail=foreign_lines[0][:200]),
        )


def _health_probe_url(env: dict[str, str]) -> tuple[str, list[str]]:
    from app.services.panel_paths import api_prefix, normalize_access_path

    class _PathSettings:
        access_path = normalize_access_path(env.get("ACCESS_PATH", ""))

    health_path = f"{api_prefix(_PathSettings())}/health"
    app_port = env.get("BACKEND_PORT", env.get("APP_PORT", "8000"))
    use_https = _env_bool(env.get("USE_HTTPS"))
    ssl_cert = (env.get("SSL_CERT") or "").strip()
    if use_https and ssl_cert:
        return f"https://127.0.0.1:{app_port}{health_path}", ["curl", "-ksf", "--max-time", "5"]
    return f"http://127.0.0.1:{app_port}{health_path}", ["curl", "-sf", "--max-time", "5"]


def _check_http_probe(
    env: dict[str, str],
    report: DiagnosticsReport,
    run_cmd: RunCmd,
) -> None:
    url, curl_prefix = _health_probe_url(env)
    app_port = env.get("BACKEND_PORT", env.get("APP_PORT", "8000"))

    if _env_bool(env.get("BEHIND_NGINX")):
        domain = (env.get("DOMAIN") or "").strip()
        host = domain.split(":")[0] if domain else ""
        if host and shutil.which("curl"):
            from app.services.panel_paths import api_prefix, normalize_access_path
            from app.services.panel_publish_info import public_https_origin_host

            class _PathSettings:
                access_path = normalize_access_path(env.get("ACCESS_PATH", ""))

            try:
                https_public_port = int(env.get("HTTPS_PUBLIC_PORT", "443") or "443")
            except ValueError:
                https_public_port = 443
            origin_host = public_https_origin_host(host, https_public_port)
            public_url = f"https://{origin_host}{api_prefix(_PathSettings())}/health"
            proc = run_cmd(["curl", "-sf", "--max-time", "5", public_url], 8.0)
            if proc.returncode == 0:
                _append_result(
                    report,
                    CheckResult(
                        "ok",
                        "Панель доступна снаружи через Nginx и HTTPS",
                        detail=(
                            f"Успешный ответ от {public_url}.\n\n"
                            "Как устроена ваша схема (BEHIND_NGINX=true):\n"
                            f"• Backend слушает только 127.0.0.1:{app_port} — с других машин к нему напрямую не подключиться.\n"
                            "• Пользователи заходят в панель через Nginx по домену и HTTPS.\n"
                            "• Проверка localhost (http://127.0.0.1/...) намеренно не выполнялась: "
                            "она не показывает, открывается ли сайт для людей в браузере.\n\n"
                            "Итог: внешний доступ работает — это главное для режима Nginx."
                        ),
                    ),
                )
                return
            last_err = (proc.stderr or proc.stdout or "").strip()
            _append_result(
                report,
                CheckResult(
                    "warn",
                    f"С домена не удалось получить ответ: {host}",
                    detail=(
                        f"Запрос к {public_url} не удался.\n"
                        f"Техническая информация: {last_err[:300] or 'curl завершился с ошибкой'}\n\n"
                        "BEHIND_NGINX=true: backend может быть запущен, но снаружи панель недоступна — "
                        "часто из‑за Nginx, сертификата HTTPS или DNS."
                    ),
                    hint_ru=(
                        "Проверьте: systemctl status nginx; nginx -t; сертификат для домена; "
                        "что DOMAIN в .env совпадает с адресом в браузере; "
                        "что DNS домена указывает на этот сервер."
                    ),
                ),
            )
            return

        _append_result(
            report,
            CheckResult(
                "ok",
                "Режим Nginx — пропуск проверки localhost это норма",
                detail=(
                    "В backend/.env включено BEHIND_NGINX=true — рекомендуемая схема для production.\n\n"
                    "Что это значит:\n"
                    f"• Приложение слушает только 127.0.0.1:{app_port} (localhost). "
                    "С интернета к этому порту напрямую подключиться нельзя — так и задумано.\n"
                    "• Снаружи панель открывается через Nginx: домен → HTTPS → прокси на localhost.\n\n"
                    "Почему не проверяем http://127.0.0.1:{port}/api/health:\n"
                    "• При ENFORCE_HTTPS такой запрос часто получает редирект на HTTPS, а не ответ «панель жива».\n"
                    "• Для режима Nginx важнее шаги «HTTPS и домен» и «Обратный прокси», а не прямой localhost.\n\n"
                    "Это не ошибка и не «поломка» — диагностика просто не дублирует проверку, "
                    "которая не отражает реальный способ входа пользователей."
                ).format(port=app_port),
                hint_ru=(
                    "Откройте панель в браузере по вашему домену. "
                    "Если сайт открывается — всё в порядке. "
                    "Если DOMAIN не задан в .env — задайте его (Настройки → Адрес сайта и HTTPS "
                    "или scripts/nginx-setup.sh), тогда здесь появится проверка через домен."
                ),
            ),
        )
        return

    last_err = ""
    probes: list[list[str]] = []
    if shutil.which("curl"):
        probes.append([*curl_prefix, url])
        if url.startswith("https://"):
            probes.append(["curl", "-sf", "--max-time", "5", url])
        else:
            probes.append(["curl", "-ksf", "--max-time", "5", url.replace("http://", "https://", 1)])
    if shutil.which("wget"):
        wget_url = url
        if url.startswith("https://"):
            wget_url = url.replace("https://", "http://", 1)
        probes.append(["wget", "-q", "-O", "/dev/null", "--timeout=5", wget_url])

    for cmd in probes:
        proc = run_cmd(cmd, 8.0)
        if proc.returncode == 0:
            _append_result(
                report,
                CheckResult("ok", f"Health probe OK ({url})", detail="curl/wget успешно"),
            )
            return
        last_err = (proc.stderr or proc.stdout or "").strip()

    if not probes:
        _append_result(
            report,
            CheckResult(
                "warn",
                "HTTP-probe пропущен: нет curl и wget",
                hint_ru="apt install curl",
            ),
        )
        return

    _append_result(
        report,
        CheckResult(
            "fail",
            f"Нет ответа от {url}",
            detail=last_err,
            hint_ru="Проверьте journalctl и что uvicorn слушает BACKEND_PORT (HTTP или HTTPS).",
        ),
    )


def _nginx_site_path(domain: str) -> str:
    safe = domain.replace(".", "_")
    return f"/etc/nginx/sites-available/{safe}"


def _check_nginx(
    env: dict[str, str],
    report: DiagnosticsReport,
    run_cmd: RunCmd,
) -> None:
    domain = (env.get("DOMAIN") or "").strip()
    if not domain:
        _append_result(report, CheckResult("ok", "DOMAIN не задан — проверка nginx пропущена"))
        return

    app_port = env.get("BACKEND_PORT", env.get("APP_PORT", "8000"))
    conf_path = _nginx_site_path(domain)

    if os.path.isfile(conf_path):
        _append_result(report, CheckResult("ok", f"Конфиг nginx: {conf_path}"))
    else:
        _append_result(
            report,
            CheckResult(
                "warn",
                "Конфиг nginx для DOMAIN не найден",
                detail=conf_path,
                hint_ru="Настройте reverse-proxy или уберите DOMAIN из .env.",
            ),
        )
        return

    with open(conf_path, encoding="utf-8") as fh:
        conf_text = fh.read()

    expected = f"proxy_pass http://127.0.0.1:{app_port}"
    if expected in conf_text or f"127.0.0.1:{app_port}" in conf_text:
        _append_result(
            report,
            CheckResult("ok", f"proxy_pass указывает на порт {app_port}"),
        )
    else:
        _append_result(
            report,
            CheckResult(
                "warn",
                f"proxy_pass может не указывать на порт {app_port}",
                hint_ru=f"Проверьте proxy_pass http://127.0.0.1:{app_port} в {conf_path}",
            ),
        )

    nginx_t = run_cmd(["nginx", "-t"], 10.0)
    combined = ((nginx_t.stdout or "") + (nginx_t.stderr or "")).strip()
    if nginx_t.returncode == 0:
        _append_result(report, CheckResult("ok", "nginx -t успешно"))
    else:
        _append_result(
            report,
            CheckResult(
                "fail",
                "nginx -t завершился с ошибкой",
                detail=combined[:300],
                hint_ru="Исправьте синтаксис конфига и: systemctl reload nginx",
            ),
        )

    nginx_active = run_cmd(["systemctl", "is-active", "nginx"], 5.0)
    if (nginx_active.stdout or "").strip() == "active":
        _append_result(report, CheckResult("ok", "Сервис nginx активен"))
    else:
        _append_result(
            report,
            CheckResult(
                "warn",
                "Сервис nginx не активен",
                detail=(nginx_active.stderr or nginx_active.stdout or "").strip(),
                hint_ru="systemctl start nginx && systemctl enable nginx",
            ),
        )


IP_ACCESS_CHECK_ID = "ip_access"
IP_ACCESS_TITLE = "Доступ к панели по IP сервера"
_DEFAULT_DENY_FILE = "00-adminpanelaz-default-deny"
CLOSE_IP_ACCESS_ACTION = {"id": "close_ip_access", "label": "Закрыть доступ по IP"}
_IP_ACCESS_FIREWALL_HINT = (
    "Если панель не должна открываться у всех — разрешите вход только с ваших адресов "
    "(Настройки → Защита входа) или закройте порт firewall'ом."
)
_SKIP_REASONS_RU = {
    "existing_default_server": "там уже есть свой default_server",
    "foreign_first": "первым объявлен другой сайт — по IP отвечает он",
    "ip_server_name": "у сайта IP в server_name — HTTPS по IP не закрывается",
    "no_cert": "nginx старше 1.19.4 и нет сертификата-заглушки — HTTPS по IP не закрывается",
}


def read_diagnostics_env(ctx: DiagnosticsContext) -> dict[str, str]:
    return _read_env_file(os.path.join(ctx.backend_dir(), ".env"))


def _port_label(port: dict) -> str:
    kind = "HTTPS" if port.get("kind") == "https" else "HTTP"
    return f"{port.get('port')} ({kind})"


def _ports_with_action(result: DefaultDenyResult, action: str) -> list[dict]:
    return [p for p in result.ports if p.get("action") == action]


def _skipped_ports_note(result: DefaultDenyResult) -> str:
    lines = [
        f"• порт {_port_label(p)}: {_SKIP_REASONS_RU.get(str(p.get('reason')), str(p.get('reason')))}"
        for p in _ports_with_action(result, "skip")
    ]
    return ("Не трогаются:\n" + "\n".join(lines)) if lines else ""


def _join_paragraphs(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part)


def ip_access_check_result(result: DefaultDenyResult, ctx: DiagnosticsContext) -> CheckResult:
    """Результат scripts/nginx-default-deny.sh → проверка «Доступ к панели по IP сервера»."""
    apply_cmd = f"sudo bash {default_deny_script_path(ctx.install_dir)} --apply"
    install_ports = ", ".join(_port_label(p) for p in _ports_with_action(result, "install"))
    skipped = _skipped_ports_note(result)

    if result.status is None:
        return CheckResult(
            "warn",
            f"{IP_ACCESS_TITLE}: проверить не удалось",
            detail=result.message or "Скрипт проверки не вернул результат",
            hint_ru=(
                "Панель опубликована через nginx, но проверка сервера по умолчанию не выполнилась — "
                "закрыт ли доступ по IP, неизвестно. Запустите в консоли "
                f"sudo bash {default_deny_script_path(ctx.install_dir)} --check и посмотрите ошибку."
            ),
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status == "disabled" and result.installed:
        return CheckResult(
            "warn",
            f"{IP_ACCESS_TITLE}: отключено, но сервер по умолчанию ещё стоит",
            detail=(
                f"В backend/.env задано NGINX_DEFAULT_DENY=0, а файл {_DEFAULT_DENY_FILE} остался в nginx "
                "и по-прежнему отклоняет запросы по IP сервера и без имени домена."
            ),
            hint_ru=f"Уберите его в консоли: {apply_cmd}",
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status == "disabled":
        return CheckResult(
            "ok",
            f"{IP_ACCESS_TITLE}: закрытие отключено (NGINX_DEFAULT_DENY=0)",
            detail=(
                "В backend/.env задано NGINX_DEFAULT_DENY=0: панель не ставит сервер по умолчанию nginx, "
                "и по IP сервера она открывается. Так нужно, если перед сервером стоит свой reverse proxy, "
                "который подключается по IP. Чтобы закрыть доступ, настройте в прокси передачу домена "
                "(proxy_ssl_server_name on, proxy_ssl_name и Host — домен панели), уберите флаг и выполните "
                f"{apply_cmd}"
            ),
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status == "installed" and any(p.get("reason") == "no_cert" for p in result.ports):
        return CheckResult(
            "warn",
            "Запросы по IP сервера отклоняются только по HTTP",
            detail=_join_paragraphs(
                f"Сервер по умолчанию nginx закрывает порты: {install_ports}. "
                "Для HTTPS nginx старше 1.19.4 нужен сертификат-заглушка, а создать его не удалось — "
                "по IP сервера через HTTPS по-прежнему открывается панель.",
                skipped,
            ),
            hint_ru=(
                "Обновите nginx до 1.19.4 или новее либо установите openssl (apt install openssl), "
                f"затем выполните в консоли: {apply_cmd}"
            ),
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status == "installed":
        return CheckResult(
            "ok",
            "Запросы по IP сервера отклоняются",
            detail=_join_paragraphs(
                f"Сервер по умолчанию nginx (00-adminpanelaz-default-deny) отклоняет запросы по IP сервера "
                f"и к чужим именам на портах: {install_ports}. Панель открывается только по своему домену.",
                skipped,
                f"Вернуть доступ по IP: добавьте NGINX_DEFAULT_DENY=0 в backend/.env и выполните {apply_cmd}",
            ),
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status == "own_default":
        return CheckResult(
            "ok",
            "Запросы по IP сервера обрабатывает ваш сервер по умолчанию",
            detail=_join_paragraphs(
                "На портах панели уже есть свой default_server — по IP сервера отвечает он, а не панель. "
                "Панель его не заменяет.",
                skipped,
            ),
            check_id=IP_ACCESS_CHECK_ID,
        )
    if result.status in ("needed", "outdated"):
        if result.status == "needed":
            title = "Панель открывается по IP сервера"
            lead = (
                "Без сервера по умолчанию nginx отдаёт запросы по голому IP и к чужим именам vhost'у панели. "
                f"Нужно закрыть порты: {install_ports}."
            )
        else:
            title = "Сервер по умолчанию nginx устарел"
            lead = (
                "Файл 00-adminpanelaz-default-deny не совпадает с текущими портами панели и портала — "
                f"часть запросов по IP может доходить до панели. Нужные порты: {install_ports or 'нет'}."
            )
        return CheckResult(
            "warn",
            title,
            detail=_join_paragraphs(lead, skipped),
            hint_ru=(
                "Нажмите «Закрыть доступ по IP»: nginx получит сервер по умолчанию и перечитает "
                f"конфигурацию без перезапуска. Из консоли: {apply_cmd}\n\n"
                "После этого панель открывается только по своему домену. Если перед сервером стоит ещё "
                "один reverse proxy, сначала включите в нём передачу домена (proxy_ssl_server_name on, "
                "proxy_ssl_name и Host — домен панели), иначе он потеряет связь с панелью. "
                "Если прокси настраивать не хотите, оставьте доступ по IP открытым: "
                "NGINX_DEFAULT_DENY=0 в backend/.env."
            ),
            check_id=IP_ACCESS_CHECK_ID,
            action=dict(CLOSE_IP_ACCESS_ACTION),
        )

    if not result.ports:
        return CheckResult(
            "ok",
            f"{IP_ACCESS_TITLE}: vhost панели в nginx не найден",
            detail="В nginx нет vhost'а панели или портала на своих портах — закрывать по IP нечего.",
            hint_ru=_IP_ACCESS_FIREWALL_HINT,
            check_id=IP_ACCESS_CHECK_ID,
        )
    return CheckResult(
        "ok",
        f"{IP_ACCESS_TITLE}: панель по IP не отвечает",
        detail=_join_paragraphs(
            "Сервер по умолчанию панели не нужен: на её портах по IP сервера отвечает другой сайт "
            "или панель сама открывается по IP.",
            skipped,
        ),
        check_id=IP_ACCESS_CHECK_ID,
    )


def _check_ip_access(
    ctx: DiagnosticsContext,
    env: dict[str, str],
    report: DiagnosticsReport,
    run_cmd: RunCmd,
) -> None:
    if not is_nginx_publish_mode(env):
        mode = (env.get("PUBLISH_MODE") or "").strip() or "без nginx"
        _append_result(
            report,
            CheckResult(
                "ok",
                f"{IP_ACCESS_TITLE}: проверка пропущена",
                detail=(
                    f"Панель опубликована без nginx ({mode}) и отвечает на IP-адрес и порт сервера — "
                    "так устроена прямая публикация."
                ),
                hint_ru=_IP_ACCESS_FIREWALL_HINT,
                check_id=IP_ACCESS_CHECK_ID,
            ),
        )
        return
    result = run_default_deny_script(default_deny_script_path(ctx.install_dir), "--check", run_cmd=run_cmd)
    _append_result(report, ip_access_check_result(result, ctx))


def _build_summary(report: DiagnosticsReport, ctx: DiagnosticsContext) -> None:
    summary_detail = (
        f"ok={report.ok_count}, warn={report.warn_count}, fail={report.fail_count}"
    )
    if report.has_failures():
        status: Status = "fail"
        title = "Диагностика завершена с ошибками"
    elif report.warn_count:
        status = "warn"
        title = "Диагностика завершена с предупреждениями"
    else:
        status = "ok"
        title = "Диагностика: критических проблем не найдено"

    _append_result(report, CheckResult(status, title, detail=summary_detail))

    if report.has_failures():
        base_cmds = [
            f"systemctl restart {ctx.service_name}",
            f"journalctl -u {ctx.service_name} -n 50 --no-pager",
        ]
        for cmd in base_cmds:
            if cmd not in report.recommended_commands:
                report.recommended_commands.append(cmd)

        diag_cmd = f"{ctx.install_dir}/scripts/site-diagnostics.sh"
        if diag_cmd not in report.recommended_commands:
            report.recommended_commands.append(diag_cmd)


def run_site_diagnostics(
    ctx: DiagnosticsContext,
    *,
    run_cmd: RunCmd | None = None,
    steps: frozenset[DiagnosticStep] | None = None,
) -> DiagnosticsReport:
    """Последовательная диагностика запуска сайта."""
    runner = run_cmd or _default_run_cmd
    if steps is not None and not steps:
        raise ValueError("At least one diagnostic step must be selected")
    report = DiagnosticsReport(selected_steps=steps)

    env_path = os.path.join(ctx.backend_dir(), ".env")
    env = _read_env_file(env_path) if os.path.isfile(env_path) else {}

    if steps is None or "systemd" in steps:
        with _timed_step(report, "systemd"):
            _check_systemd(ctx, env, report, runner)
    if steps is None or "files" in steps:
        with _timed_step(report, "files"):
            env = _check_project_files(ctx, report)
    if steps is None or "https" in steps:
        with _timed_step(report, "https"):
            _check_https(env, report)
    if steps is None or "port" in steps:
        with _timed_step(report, "port"):
            _check_port(env, report, runner)
    if steps is None or "http" in steps:
        with _timed_step(report, "http"):
            _check_http_probe(env, report, runner)
    if steps is None or "nginx" in steps:
        with _timed_step(report, "nginx"):
            _check_nginx(env, report, runner)
            _check_ip_access(ctx, env, report, runner)
    if steps is None or "firewall" in steps:
        with _timed_step(report, "firewall"):
            _check_firewall_tools(report, runner)
    with _timed_step(report, "summary"):
        _build_summary(report, ctx)

    return report


def _check_firewall_tools(report: DiagnosticsReport, runner: RunCmd) -> None:
    fw = check_firewall_tools(run_cmd=runner)
    if fw.fully_ready:
        _append_result(
            report,
            CheckResult("ok", "iptables и ipset", detail=fw.operational_detail),
        )
        _check_scanner_firewall(report, runner)
        return

    parts: list[str] = []
    if fw.missing_commands:
        parts.append(f"нет команд: {', '.join(fw.missing_commands)}")
    if fw.missing_packages:
        parts.append(f"нет пакетов: {', '.join(fw.missing_packages)}")
    if fw.binaries_available and not fw.operational_ok:
        parts.append(fw.operational_detail)
    hint_pkgs = fw.missing_packages or ("iptables", "ipset")
    _append_result(
        report,
        CheckResult(
            "warn",
            "iptables и ipset (бан сканеров, whitelist порта панели)",
            detail="; ".join(parts) or fw.operational_detail,
            hint_ru=apt_install_hint(hint_pkgs),
        ),
    )


def _check_scanner_firewall(report: DiagnosticsReport, runner: RunCmd) -> None:
    from app.services.scanner_firewall_store import check_scanner_firewall, scanner_firewall_store

    if not scanner_firewall_store.firewall_enabled or scanner_firewall_store.dry_run:
        return
    issues = check_scanner_firewall(run_cmd=runner)
    if not issues:
        _append_result(
            report,
            CheckResult("ok", "Баны сканеров в firewall", detail="наборы ipset и правила DROP на месте"),
        )
        return
    _append_result(
        report,
        CheckResult(
            "warn",
            "Баны сканеров в firewall",
            detail="; ".join(issues),
            hint_ru="Перезапустите панель (systemctl restart adminpanelaz): наборы и правила создаются при старте.",
        ),
    )


def format_check_line(result: CheckResult) -> str:
    tag = result.status.upper()
    lines = [f"[{tag}] {result.title}"]
    if result.detail:
        lines.append(f"       {result.detail}")
    if result.hint_ru:
        lines.append(f"       Подсказка (Debian/Ubuntu): {result.hint_ru}")
    return "\n".join(lines)


def format_report(report: DiagnosticsReport) -> str:
    parts = [format_check_line(r) for r in report.results]
    if report.recommended_commands:
        parts.append("")
        parts.append("Рекомендуемые команды:")
        for cmd in report.recommended_commands:
            parts.append(f"  {cmd}")
    return "\n".join(parts)
