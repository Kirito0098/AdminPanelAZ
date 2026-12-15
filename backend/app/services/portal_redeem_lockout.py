"""Per-portal-token lockout for unlock-code redeem (5 failures / 10 minutes)."""

from __future__ import annotations

import hashlib

from app.services.rate_limit.sliding_window import LazyRateLimiter

_DETAIL = "Слишком много неверных попыток ввода ключа. Повторите через несколько минут."
_MAX_FAILURES = 5
_WINDOW_SECONDS = 600.0


def _portal_token_key(portal_token: str) -> str:
    return hashlib.sha256((portal_token or "").encode("utf-8")).hexdigest()


class PortalRedeemLockoutService(LazyRateLimiter):
    _prefix = "portal_redeem:"
    _label = "Portal redeem"

    def check(self, portal_token: str) -> None:
        self._get_limiter().check(
            _portal_token_key(portal_token),
            _MAX_FAILURES,
            _WINDOW_SECONDS,
            detail=_DETAIL,
        )

    def record_failure(self, portal_token: str) -> None:
        self._get_limiter().record(_portal_token_key(portal_token), _WINDOW_SECONDS)

    def record_success(self, portal_token: str) -> None:
        self._get_limiter().clear(_portal_token_key(portal_token))


portal_redeem_lockout_service = PortalRedeemLockoutService()
