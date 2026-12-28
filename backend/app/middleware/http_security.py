"""Security headers, crawl policy, and well-known files for the admin panel."""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from app.config import get_settings
from app.services.panel_paths import strip_access_path

settings = get_settings()

# Portal pages and its assets/API live at the domain root regardless of ACCESS_PATH.
_ROOT_NOINDEX_EXACT = frozenset({"/p", "/assets", "/robots.txt"})
_ROOT_NOINDEX_PREFIXES = ("/p/", "/assets/", "/api/public/")
# Panel paths in canonical form; matched after ACCESS_PATH is stripped.
_PANEL_NOINDEX_PREFIXES = (
    "/login",
    "/settings",
    "/routing",
    "/antizapret",
    "/server-monitor",
    "/logs",
    "/edit-files",
    "/feature-disabled",
    "/tg-mini",
    "/ip-blocked",
    "/api/",
)


def should_noindex_path(path: str, settings_override=None) -> bool:
    if not path:
        return False
    if path in _ROOT_NOINDEX_EXACT or any(path.startswith(prefix) for prefix in _ROOT_NOINDEX_PREFIXES):
        return True
    canonical = strip_access_path(path, settings_override if settings_override is not None else settings)
    normalized = canonical.rstrip("/") or "/"
    if normalized == "/":
        return True
    return any(normalized == prefix.rstrip("/") or canonical.startswith(prefix) for prefix in _PANEL_NOINDEX_PREFIXES)


def build_robots_txt() -> str:
    return "User-agent: *\nDisallow: /\n"


_PROBE_EXTENSIONS = frozenset(
    {"php", "asp", "aspx", "jsp", "cgi", "env", "sql", "bak", "old", "ini", "conf", "yml", "yaml", "log", "sh"}
)
_PROBE_FIRST_SEGMENTS = frozenset(
    {"phpmyadmin", "server-status", "server-info", "wp-admin", "wp-includes", "cgi-bin", "actuator"}
)


def is_scanner_probe_path(path: str) -> bool:
    """Paths no SPA route uses; answering them with index.html (200) reads as an exposed file to scanners."""
    segments = [s for s in path.split("/") if s]
    if not segments:
        return False
    if any(s.startswith(".") for s in segments):
        return True
    if segments[0].lower() in _PROBE_FIRST_SEGMENTS:
        return True
    _, dot, ext = segments[-1].rpartition(".")
    return bool(dot) and ext.lower() in _PROBE_EXTENSIONS


def get_panel_branding(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    import os

    from app.services.panel_publish_info import public_https_origin_url

    getter = environ if environ is not None else os.environ
    panel = get_settings()
    domain = (panel.domain or "").strip()
    brand = (getter.get("PANEL_BRAND_NAME", "") or "").strip() or "Admin Panel"
    panel_base_url = None
    if domain:
        panel_base_url = public_https_origin_url(domain, panel.https_public_port) or None
    return {
        "panel_brand_name": brand,
        "panel_host": domain or None,
        "panel_base_url": panel_base_url,
    }


def build_security_txt(branding: Mapping[str, Any] | None = None) -> str:
    info = dict(branding or get_panel_branding())
    panel_url = info.get("panel_base_url") or "https://localhost"
    return f"Contact: {panel_url}\n"


def is_tg_mini_path(path: str) -> bool:
    from app.services.panel_paths import api_prefix

    return path.startswith(f"{api_prefix(settings)}/tg-mini")


TG_MINI_FRAME_ANCESTORS = (
    "frame-ancestors 'self' "
    "https://web.telegram.org https://weba.telegram.org https://webk.telegram.org "
    "https://telegram.org https://t.me"
)


def generate_csp_nonce() -> str:
    return secrets.token_urlsafe(16)


def apply_csp_nonce(base_csp: str, nonce: str | None, *, relaxed: bool = False) -> str:
    if not nonce or relaxed:
        return base_csp

    def _patch_script_src(match: re.Match[str]) -> str:
        directive = match.group(1)
        directive = directive.replace("'unsafe-inline'", "")
        directive = re.sub(r"\s+", " ", directive).strip()
        nonce_token = f"'nonce-{nonce}'"
        if nonce_token not in directive:
            directive = f"{directive} {nonce_token}".strip()
        return f"script-src {directive};"

    def _patch_style_src(match: re.Match[str]) -> str:
        directive = match.group(1)
        directive = directive.replace("'unsafe-inline'", "")
        directive = re.sub(r"\s+", " ", directive).strip()
        nonce_token = f"'nonce-{nonce}'"
        if nonce_token not in directive:
            directive = f"{directive} {nonce_token}".strip()
        return f"style-src {directive};"

    csp = re.sub(r"script-src\s+([^;]+);", _patch_script_src, base_csp, count=1)
    if re.search(r"style-src\s+[^;]+;", csp):
        csp = re.sub(r"style-src\s+([^;]+);", _patch_style_src, csp, count=1)
    return csp


def csp_for_path(path: str, base_csp: str, nonce: str | None = None, *, relaxed: bool = False) -> str:
    if is_tg_mini_path(path):
        # telegram-web-app.js initializes via inline scripts; CSP nonces break initData in WebView.
        csp = base_csp
        stripped = re.sub(r"frame-ancestors[^;]*;?\s*", "", csp).strip()
        if stripped and not stripped.endswith(";"):
            stripped += ";"

        def _patch_script_src(match: re.Match[str]) -> str:
            directive = match.group(1)
            if "'unsafe-inline'" not in directive:
                directive = f"{directive} 'unsafe-inline'".strip()
            return f"script-src {directive};"

        stripped = re.sub(r"script-src\s+([^;]+);", _patch_script_src, stripped, count=1)
        return f"{stripped} {TG_MINI_FRAME_ANCESTORS};".strip()

    csp = apply_csp_nonce(base_csp, nonce, relaxed=relaxed)
    return csp


class HttpSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        settings = get_settings()
        request.state.csp_nonce = generate_csp_nonce()

        if settings.enforce_https and not self._is_secure(request):
            url = str(request.url).replace("http://", "https://", 1)
            return RedirectResponse(url=url, status_code=308)

        response = await call_next(request)

        if settings.security_headers_enabled:
            self._apply_headers(response, settings, request.url.path, request)

        return response

    @staticmethod
    def _is_secure(request: Request) -> bool:
        from app.services.ip_restriction import request_is_https

        return request_is_https(request)

    @staticmethod
    def _apply_headers(response: Response, settings, path: str, request: Request) -> None:
        tg_mini = is_tg_mini_path(path)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if not tg_mini:
            response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if path.startswith("/p/") or "/api/public/" in path:
            response.headers["Referrer-Policy"] = "no-referrer"
        else:
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if not tg_mini:
            response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if HttpSecurityMiddleware._is_secure(request):
            from app.services.panel_paths import access_path as panel_access_path, with_access_path

            login_path = with_access_path(settings, "/login").rstrip("/")
            root_path = (panel_access_path(settings) or "/").rstrip("/")
            coop = "same-origin-allow-popups" if path.rstrip("/") in {login_path, root_path} else "same-origin"
            response.headers.setdefault("Cross-Origin-Opener-Policy", coop)
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        # With a self-signed certificate HSTS takes away the browser's "proceed anyway".
        self_signed = settings.publish_mode.endswith("_selfsigned")
        if (settings.is_production or settings.behind_nginx) and not self_signed:
            response.headers.setdefault(
                "Strict-Transport-Security",
                f"max-age={settings.hsts_max_age}",
            )
        if settings.content_security_policy:
            csp = csp_for_path(
                path,
                settings.content_security_policy,
                request.state.csp_nonce,
                relaxed=settings.csp_relaxed_dev,
            )
            response.headers["Content-Security-Policy"] = csp
        if should_noindex_path(path):
            response.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
