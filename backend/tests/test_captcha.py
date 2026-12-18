"""Captcha text: cryptographic randomness and unchanged alphanumeric shape."""

from __future__ import annotations

import string

from app.services import captcha as captcha_module
from app.services.captcha import CaptchaService


def test_captcha_text_uses_cryptographic_choice(monkeypatch):
    alphabet = string.ascii_uppercase + string.digits
    picked: list[str] = []

    def fake_choice(chars: str) -> str:
        picked.append(chars)
        return "A"

    monkeypatch.setattr(captcha_module.secrets, "choice", fake_choice)
    monkeypatch.setattr(
        captcha_module.random,
        "choices",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("random.choices must not generate captcha text")),
    )

    text = CaptchaService().generate_text()

    assert text == "AAAAAA"
    assert picked == [alphabet] * 6


def test_captcha_text_shape_is_unchanged():
    alphabet = set(string.ascii_uppercase + string.digits)
    for _ in range(50):
        text = CaptchaService().generate_text()
        assert len(text) == 6
        assert set(text) <= alphabet
