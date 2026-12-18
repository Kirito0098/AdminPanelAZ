"""Captcha generation for login brute-force protection."""

from __future__ import annotations

import io
import random
import secrets
import string
from datetime import timedelta

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from app.services.image_fonts import load_image_font
from app.services.shared_state import pop_state, put_state

CAPTCHA_STATE_NAMESPACE = "captcha"
CAPTCHA_TTL = 300


class CaptchaService:
    def __init__(self, font_path: str | None = None):
        self.font_path = font_path

    def generate_text(self) -> str:
        alphabet = string.ascii_uppercase + string.digits
        return "".join(secrets.choice(alphabet) for _ in range(6))

    def create_captcha(self) -> tuple[str, bytes]:
        captcha_id = secrets.token_hex(16)
        text = self.generate_text()
        put_state(
            CAPTCHA_STATE_NAMESPACE,
            captcha_id,
            {"text": text},
            ttl=timedelta(seconds=CAPTCHA_TTL),
        )
        return captcha_id, self._render_image(text)

    def verify(self, captcha_id: str, user_input: str) -> bool:
        entry = pop_state(CAPTCHA_STATE_NAMESPACE, captcha_id)
        if not entry:
            return False
        return (user_input or "").strip().upper() == entry.get("text", "")

    def _render_image(self, text: str) -> bytes:
        width, height = 200, 60
        image = Image.new("RGB", (width, height), color=(255, 255, 255))
        draw = ImageDraw.Draw(image)
        try:
            if self.font_path:
                font = ImageFont.truetype(self.font_path, 36)
            else:
                font = load_image_font(36, bold=True)
        except (OSError, RuntimeError):
            font = ImageFont.load_default()
        x_offset = 20
        for char in text:
            angle = random.randint(-12, 12)
            char_img = Image.new("RGBA", (40, 50), (255, 255, 255, 0))
            char_draw = ImageDraw.Draw(char_img)
            char_draw.text((0, 0), char, font=font, fill=(0, 0, 0))
            char_img = char_img.rotate(angle, expand=1, resample=Image.BICUBIC)
            image.paste(char_img, (x_offset, 10), char_img)
            x_offset += 28
        for _ in range(120):
            x, y = random.randint(0, width), random.randint(0, height)
            draw.ellipse((x, y, x + 2, y + 2), fill=(200, 200, 200))
        image = image.filter(ImageFilter.GaussianBlur(radius=0.4))
        image = ImageEnhance.Contrast(image).enhance(1.4)
        buf = io.BytesIO()
        image.save(buf, "PNG")
        return buf.getvalue()


captcha_service = CaptchaService()
