"""IP-blocked dwell page (ported from AdminAntizapret ip_blocked blueprint)."""

import time
from html import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.services.ip_restriction import ip_restriction_service, rate_limit_ip_key
from app.services.panel_paths import api_prefix, with_access_path
from app.services.rate_limit.sliding_window import LazyRateLimiter

router = APIRouter(tags=["ip-blocked"])
settings = get_settings()
_BLOCKED_PAGE_PATH = with_access_path(settings, "/ip-blocked")
_BLOCKED_PING_PATH = f"{api_prefix(settings)}/ip-blocked/ping"
_LOGIN_PATH = with_access_path(settings, "/login")

class _IpBlockedPingRateLimiter(LazyRateLimiter):
    _prefix = "ip_blocked_ping:"
    _label = "IP blocked ping"

    def consume(self, client_ip: str) -> None:
        self._get_limiter().consume(
            rate_limit_ip_key(client_ip),
            30,
            60.0,
            detail="Слишком много запросов. Повторите позже.",
        )


_ip_blocked_ping_limiter = _IpBlockedPingRateLimiter()

BLOCKED_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Доступ ограничен</title>
<style nonce="{nonce}">
body{{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}}
.container{{max-width:480px;text-align:center}}
.lock{{font-size:48px;margin-bottom:16px}}
h1{{color:#f87171;margin:0 0 8px}}
.subtitle{{color:#94a3b8;margin-bottom:24px}}
.ip-box{{background:#1e293b;border-radius:12px;padding:16px;font-family:monospace;font-size:18px;margin:16px 0}}
.info{{font-size:13px;color:#64748b}}
.toast{{position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#7f1d1d;color:#fecaca;padding:12px 20px;border-radius:8px;display:none}}
</style>
</head>
<body>
<div class="container">
<div class="lock">🔒</div>
<h1>Доступ ограничен</h1>
<p class="subtitle">Ваш IP-адрес не входит в список разрешённых для доступа к этой системе. Если доступ вам нужен, отправьте этот адрес администратору.</p>
<div class="ip-box" id="ipDisplay">{client_ip}</div>
<p class="info">Время: {current_time}</p>
{dwell_note}
<p class="info">Вы администратор? Добавьте этот адрес в список с разрешённого адреса. Если такого нет, зайдите на сервер по SSH и в консольном меню панели откройте «Аварийно» → «Отключить белый список IP».</p>
</div>
<div class="toast" id="toast">Адрес временно заблокирован для панели</div>
<script nonce="{nonce}">
const dwellEnabled={dwell_enabled};
const dwellSeconds={dwell_seconds};
const pingUrl="{ping_url}";
let pingTimer=null;
async function ping(){{
  if(!dwellEnabled)return;
  try{{
    const r=await fetch(pingUrl,{{method:"POST",credentials:"same-origin"}});
    const d=await r.json();
    if(d.banned){{document.getElementById("toast").style.display="block";if(pingTimer)clearInterval(pingTimer);}}
  }}catch(e){{}}
}}
if(dwellEnabled){{ping();pingTimer=setInterval(ping,5000);}}
</script>
</body>
</html>"""


@router.get(_BLOCKED_PAGE_PATH)
def ip_blocked_page(request: Request, db: Session = Depends(get_db)):
    ip_settings = ip_restriction_service.get_settings(db)
    if not ip_settings.get("ip_restriction_enabled"):
        return RedirectResponse(url=_LOGIN_PATH, status_code=302)
    client_ip = ip_restriction_service.get_client_ip(request)
    if ip_restriction_service.is_ip_allowed(db, client_ip):
        return RedirectResponse(url=_LOGIN_PATH, status_code=302)
    dwell = ip_restriction_service.touch_ip_blocked_presence(db, client_ip)
    if dwell.get("banned"):
        return JSONResponse(status_code=403, content={"detail": "Доступ заблокирован"})
    scanner_settings = ip_restriction_service._scanner_runtime_settings(db)
    nonce = getattr(request.state, "csp_nonce", None)
    if not nonce:
        from app.middleware.http_security import generate_csp_nonce

        nonce = generate_csp_nonce()
    html = BLOCKED_HTML.format(
        nonce=escape(nonce, quote=True),
        client_ip=escape(client_ip),
        current_time=time.strftime("%Y-%m-%d %H:%M:%S"),
        dwell_note=(
            f'<p class="info">Закройте страницу: через {scanner_settings["ip_blocked_dwell_seconds"]} сек. '
            "панель временно заблокирует этот адрес.</p>"
            if scanner_settings["block_ip_blocked_dwell"]
            else ""
        ),
        dwell_enabled="true" if scanner_settings["block_ip_blocked_dwell"] else "false",
        dwell_seconds=scanner_settings["ip_blocked_dwell_seconds"],
        ping_url=_BLOCKED_PING_PATH,
    )
    return HTMLResponse(html)


@router.api_route(_BLOCKED_PING_PATH, methods=["GET", "POST"])
def ip_blocked_ping(request: Request, db: Session = Depends(get_db)):
    ip_settings = ip_restriction_service.get_settings(db)
    if not ip_settings.get("ip_restriction_enabled"):
        return JSONResponse(status_code=404, content={"success": False, "message": "IP-ограничения выключены"})
    client_ip = ip_restriction_service.get_client_ip(request)
    _ip_blocked_ping_limiter.consume(client_ip)
    if ip_restriction_service.is_ip_allowed(db, client_ip):
        return {"banned": False, "tracking": False}
    dwell = ip_restriction_service.touch_ip_blocked_presence(db, client_ip)
    if dwell.get("banned"):
        return JSONResponse(
            status_code=403,
            content={"success": False, "message": f"Доступ запрещён с вашего IP: {client_ip}", **dwell},
        )
    return {"success": True, **dwell}
