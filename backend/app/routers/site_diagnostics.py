"""Runbook API: in-panel wrapper for site-diagnostics-cli."""

from __future__ import annotations

import logging
from typing import Annotated
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import User
from app.services.action_log import log_action
from app.services.background_tasks import background_task_service
from app.services.nginx_default_deny import (
    DefaultDenyResult,
    is_nginx_publish_mode,
    run_default_deny_script,
    script_path as default_deny_script_path,
)
from app.services.site_diagnostics import (
    DiagnosticStep,
    check_result_to_dict,
    ip_access_check_result,
    read_diagnostics_env,
    report_to_dict,
    resolve_diagnostics_context,
    run_site_diagnostics,
)
from app.services.task_conflicts import conflict_response, panel_ops_lock

router = APIRouter(prefix="/site-diagnostics", tags=["site-diagnostics"])
logger = logging.getLogger(__name__)
_CLOSE_IP_TASK_TYPE = "site_diagnostics_close_ip"

_REFUSE_NOT_APPLICABLE = (
    "Закрывать нечего: на портах панели по IP сервера отвечает другой сайт "
    "или vhost панели в nginx не найден."
)
_REFUSE_OWN_DEFAULT = (
    "На портах панели уже есть ваш сервер по умолчанию nginx — панель его не заменяет."
)
_REFUSE_DISABLED = (
    "Закрытие доступа по IP отключено: в backend/.env задано NGINX_DEFAULT_DENY=0. "
    "Уберите флаг, если перед сервером нет своего reverse proxy или он передаёт домен панели."
)
# Фоновые задачи, которые переписывают конфигурацию nginx и перезагружают его.


# Запрос с сервера по SSH-туннелю приходит мимо nginx — default-deny его не задевает.
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _host_without_port(raw: str) -> str:
    host = raw.strip().lower()
    if host.startswith("["):
        host = host[1 : host.find("]")] if "]" in host else host[1:]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def _panel_domain_url(env: dict[str, str], domain_host: str) -> str:
    from app.services.panel_paths import normalize_access_path
    from app.services.panel_publish_info import public_https_origin_host

    try:
        https_port = int(env.get("HTTPS_PUBLIC_PORT", "443") or "443")
    except ValueError:
        https_port = 443
    access_path = normalize_access_path(env.get("ACCESS_PATH", ""))
    return f"https://{public_https_origin_host(domain_host, https_port)}{access_path}/"


def _opened_not_by_domain_detail(request: Request, env: dict[str, str]) -> str | None:
    """После default-deny nginx отвечает только по DOMAIN: админ, открывший панель иначе, её потеряет."""
    domain_host = _host_without_port(env.get("DOMAIN") or "")
    if not domain_host:
        return (
            "В backend/.env не задан DOMAIN — после закрытия доступа по IP панель не откроется ни по какому адресу. "
            "Опубликуйте панель по домену (Адрес сайта и HTTPS) и повторите."
        )
    host = _host_without_port(request.headers.get("host") or "")
    if host == domain_host or host in _LOCAL_HOSTS:
        return None
    url = _panel_domain_url(env, domain_host)
    return (
        f"Панель сейчас открыта по адресу {host or 'без имени'}, а после закрытия доступа по IP nginx будет "
        f"отвечать только по {url} — вы потеряете доступ к панели. "
        f"Откройте панель по {url} и нажмите «Закрыть доступ по IP» там."
    )


def _front_proxy_detail(request: Request, env: dict[str, str], script: str) -> str | None:
    """Ещё один прокси перед nginx панели обычно ходит к нему по IP без SNI — default-deny отклонит и его."""
    if request.headers.get("cf-connecting-ip"):
        return None
    chain = [part.strip() for part in (request.headers.get("x-forwarded-for") or "").split(",") if part.strip()]
    if len(chain) < 2:
        return None
    domain = _host_without_port(env.get("DOMAIN") or "")
    return (
        f"Панель открыта через ещё один прокси перед nginx этого сервера (цепочка адресов: {', '.join(chain)}). "
        "После закрытия доступа по IP nginx отклоняет подключения без имени домена в TLS (SNI), и прокси, "
        "который подключается к серверу по IP, потеряет связь с панелью. Сначала добавьте в его конфигурацию "
        f"proxy_ssl_server_name on; proxy_ssl_name {domain}; proxy_set_header Host {domain}; — "
        f"затем закройте доступ в консоли сервера: sudo bash {script} --apply. "
        "Если прокси настраивать не хотите, оставьте доступ по IP открытым: NGINX_DEFAULT_DENY=0 в backend/.env "
        "(тогда и публикация панели не будет ставить сервер по умолчанию)."
    )


def _nginx_task_conflict_response() -> JSONResponse | None:
    return conflict_response()


def _finish_close_ip_task(task_id: str, *, ok: bool, message: str) -> None:
    fields: dict[str, object] = {
        "status": "completed" if ok else "failed",
        "finished_at": datetime.now(timezone.utc),
        "progress_percent": 100,
    }
    if ok:
        fields.update(progress_stage="Готово", message="Закрытие доступа по IP завершено")
    else:
        fields.update(
            progress_stage="Ошибка выполнения",
            message="Закрытие доступа по IP не выполнено",
            error=message,
        )
    try:
        background_task_service.update_background_task(task_id, **fields)
    except Exception:  # noqa: BLE001 - task row is history; do not mask the nginx result
        logger.exception("Failed to finalize close-ip task %s", task_id)


def _close_ip_access_message(result: DefaultDenyResult) -> str:
    if result.status in ("not_applicable", "own_default"):
        if result.changed:
            return (
                "Устаревший сервер по умолчанию убран — закрывать по IP больше нечего; "
                "nginx перечитал конфигурацию"
            )
        return "Закрывать по IP нечего — nginx не перезагружался"
    if result.changed:
        message = "Доступ к панели по IP сервера закрыт — nginx перечитал конфигурацию"
    else:
        message = "Доступ по IP уже был закрыт — nginx не перезагружался"
    if any(p.get("reason") == "no_cert" for p in result.ports):
        message += ". HTTPS по IP остался открыт: нет сертификата-заглушки (nginx старше 1.19.4)"
    return message


@router.post("/run")
def run_site_diagnostics_api(
    _: User = Depends(require_admin),
    steps: Annotated[list[DiagnosticStep] | None, Query(min_length=1, max_length=7)] = None,
):
    ctx = resolve_diagnostics_context()
    report = run_site_diagnostics(ctx, steps=frozenset(steps)) if steps else run_site_diagnostics(ctx)
    return report_to_dict(report, ctx)


@router.post("/close-ip-access")
def close_ip_access_api(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Ставит только сервер по умолчанию nginx (00-adminpanelaz-default-deny) и делает reload."""
    ctx = resolve_diagnostics_context()
    env = read_diagnostics_env(ctx)
    if not is_nginx_publish_mode(env):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Панель опубликована без nginx — закрыть доступ по IP через nginx нельзя. "
            "Ограничьте вход в разделе «Защита входа» или firewall'ом.",
        )
    script = default_deny_script_path(ctx.install_dir)
    refusal = _opened_not_by_domain_detail(request, env) or _front_proxy_detail(request, env, str(script))
    if refusal is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
    with panel_ops_lock(db):
        conflict = _nginx_task_conflict_response()
        if conflict is not None:
            return conflict
        task_id = background_task_service.create_queued_task(
            _CLOSE_IP_TASK_TYPE,
            "Закрытие доступа по IP выполняется",
            created_by_username=admin.username,
        )
    background_task_service.update_background_task(
        task_id,
        status="running",
        started_at=datetime.now(timezone.utc),
        message="Закрытие доступа по IP…",
        progress_percent=10,
        progress_stage="Проверка nginx…",
    )

    try:
        current = run_default_deny_script(script, "--check")
        if current.status is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Не удалось проверить nginx: {current.message}",
            )
        if current.status == "not_applicable":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_REFUSE_NOT_APPLICABLE)
        if current.status == "own_default":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_REFUSE_OWN_DEFAULT)
        if current.status == "disabled":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_REFUSE_DISABLED)

        result = run_default_deny_script(script, "--apply")

        from app.services.ip_restriction import ip_restriction_service

        if result.ok:
            details = f"status={result.status} changed={'true' if result.changed else 'false'}"
        else:
            details = f"status=failed error={result.error or 'unknown'} message={result.message}"
        log_action(
            db,
            action="site_diagnostics_close_ip_access",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=details,
        )
        if not result.ok:
            reason = result.message or "nginx не принял изменения"
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Не удалось закрыть доступ по IP: {reason}",
            )

        message = _close_ip_access_message(result)
        check = ip_access_check_result(result, ctx)
        check.category = "nginx"
        response = {
            "success": True,
            "status": result.status,
            "changed": result.changed,
            "message": message,
            "check": check_result_to_dict(check),
        }
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        _finish_close_ip_task(task_id, ok=False, message=detail)
        raise
    except Exception as exc:  # noqa: BLE001 - the task row must not stay running if the sync step raises
        _finish_close_ip_task(task_id, ok=False, message=str(exc))
        raise

    _finish_close_ip_task(task_id, ok=True, message=message)
    return response
