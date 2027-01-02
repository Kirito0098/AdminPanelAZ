"""Weekly NOC report as a single Telegram photo (Pillow)."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any

from PIL import Image, ImageDraw

from app.services.image_fonts import load_image_font
from app.services.protocols import protocol_badge
from app.services.traffic_limit import human_bytes


class _Theme:
    WIDTH = 900
    PAD = 24
    GAP = 12
    BG = "#171719"
    CARD = "#242427"
    LINE = "#404045"
    TEXT = "#fafafa"
    MUTED = "#bcbcc5"
    ACCENT = "#ff995f"
    SUCCESS = "#6ed9af"
    DANGER = "#ff8787"


def _when(value: datetime | None, *, year: bool = False) -> str:
    if not value:
        return "—"
    if value.tzinfo:
        value = value.astimezone(timezone.utc)
    return value.strftime("%d.%m.%Y %H:%M" if year else "%d.%m %H:%M")


def _number(value: float | int | None) -> str:
    if value is None:
        return "—"
    return str(int(value)) if value == int(value) else f"{value:.1f}"


def _pair(avg: float | None, peak: float | None) -> str:
    return f"{_number(avg)} / {_number(peak)}"


class NocWeeklyImageRenderer:
    """Measure and paint the same layout so optional rows never clip the footer."""

    def __init__(self, report_data: dict[str, Any]):
        self.data = report_data
        self.summary = report_data.get("summary") or {}
        self.protocols = [key for key in ("openvpn", "wireguard") if self.summary.get(f"{key}_enabled", True)]
        if self.summary.get("awg2_enabled"):
            self.protocols.append("amneziawg2")
        self.fonts = {}
        self.draw: ImageDraw.ImageDraw | None = None

    def render(self) -> bytes:
        self.draw = None
        height = self._layout()
        image = Image.new("RGB", (_Theme.WIDTH, height), _Theme.BG)
        self.draw = ImageDraw.Draw(image)
        self._layout()
        self.draw = None
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()

    def _text(self, x, y, width, text, size=27, color=_Theme.TEXT, *, bold=False, right=False):
        if self.draw is None:
            return
        text = " ".join(str(text).split()) or "—"
        # Prefer smaller digits to silently dropping the peak or the traffic unit.
        for candidate in (size, 22, 18) if right or text[0].isdigit() else (size,):
            key = candidate, bold
            if key not in self.fonts:
                self.fonts[key] = load_image_font(candidate, bold=bold)
            font = self.fonts[key]
            if font.getlength(text) <= width:
                break
        if font.getlength(text) > width:
            lo, hi = 0, len(text)
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if font.getlength(text[:mid] + "…") <= width:
                    lo = mid
                else:
                    hi = mid
            text = text[:lo] + "…"
        self.draw.text((x + width if right else x, y), text, color, font, anchor="rm" if right else "lm")

    def _card(self, y, height, x=_Theme.PAD, width=_Theme.WIDTH - 2 * _Theme.PAD):
        if self.draw:
            self.draw.rounded_rectangle((x, y, x + width, y + height), 18, _Theme.CARD, _Theme.LINE)

    def _heading(self, y, title, note):
        self._text(24, y + 34, 400, title, 32, bold=True)
        self._text(430, y + 34, 446, note, 24, _Theme.MUTED, right=True)
        return y + 66

    def _overview(self, y):
        t = _Theme
        s = self.summary
        period = self.data.get("period") or {}
        self._text(24, y + 25, 610, "Недельный отчёт", 46, bold=True)
        self._text(640, y + 25, 236, "AdminPanelAZ", 28, t.ACCENT, bold=True, right=True)
        start, end = (_when(period.get(key), year=True) for key in ("start", "end"))
        self._text(24, y + 78, 852, f"{start}  —  {end}  UTC", 28, t.MUTED)
        y += 118
        limits = self.data.get("traffic_limit") or {}
        online = _pair(s.get("nodes_online"), s.get("nodes_total"))
        traffic = human_bytes(s.get("period_traffic_bytes")) or "—"
        blocks = _number(limits.get("blocks_in_period"))
        for i, (label, value) in enumerate((("Узлы в сети", online), ("Трафик за 7 дней", traffic), ("Блокировки за 7 дн.", blocks))):
            x = 24 + i * 288
            self._card(y, 112, x, 276)
            self._text(x + 16, y + 29, 244, label, 24, t.MUTED)
            self._text(x + 16, y + 75, 244, value, 38, t.ACCENT if i == 1 else t.TEXT, bold=True)
        y += 132
        delta = s.get("traffic_delta_pct")
        compare = self.data.get("compare_label") or "к прошлой неделе"
        self._text(24, y + 16, 445, f"{delta} {compare}" if delta else "Нет базы для сравнения", 26, t.ACCENT)
        self._text(470, y + 16, 406, f"Всего: {human_bytes(s.get('total_traffic_bytes')) or '—'}", 26, right=True)
        self._text(24, y + 55, 852, f"По лимиту трафика сейчас заблокировано: {_number(limits.get('blocked_now'))}", 26, t.MUTED)
        if (self.data.get("traffic_sync") or {}).get("stale"):
            self._text(24, y + 94, 852, "Данные о трафике устарели", 26, t.DANGER)
            y += 39
        return y + 76

    def _events(self, y):
        t = _Theme
        incidents = self.data.get("incidents") or []
        failures = self.data.get("cidr_failures") or []
        height = 68 + max(1, min(3, max(len(incidents), len(failures)))) * 70
        for i, (title, items) in enumerate((("Инциденты", incidents), ("Ошибки CIDR", failures))):
            x = 24 + i * 432
            self._card(y, height, x, 420)
            self._text(x + 18, y + 33, 310, title, 29, bold=True)
            self._text(x + 330, y + 33, 72, len(items), 28, t.DANGER if items else t.SUCCESS, bold=True, right=True)
            if not items:
                self._text(x + 18, y + 94, 384, "Нет событий", 26, t.SUCCESS)
            for idx, row in enumerate(items[:3]):
                line = y + 80 + idx * 70
                if i == 0:
                    name = row.get("name") or "—"
                    detail = row.get("condition") or "—"
                else:
                    name = {"partial": "Частично", "error": "Ошибка"}.get(row.get("status"), "Сбой")
                    detail = f"Провайдеров с ошибкой: {_number(row.get('providers_failed'))}"
                stamp = _when(row.get("started_at" if i else "last_triggered_at"))
                self._text(x + 18, line, 235, name, 25, t.DANGER)
                self._text(x + 256, line, 146, stamp, 22, t.MUTED, right=True)
                self._text(x + 18, line + 31, 384, detail, 24)
        return y + height

    def _metrics(self, y, node=None):
        t = _Theme
        fleet = node is None
        resources = (self.summary.get("resource_fleet") or {}) if fleet else node
        sessions = self.summary if fleet else node
        for i, (name, key) in enumerate((("CPU", "cpu"), ("RAM", "memory"), ("Диск", "disk"))):
            x = 44 + i * 278
            avg = resources.get(key + ("_avg" if fleet else "_percent"))
            peak = resources.get(key + "_peak")
            self._text(x, y, 80, name, 25, t.MUTED)
            self._text(x + 80, y, 178, _pair(avg, peak), 25, t.ACCENT if (peak or 0) >= 85 else t.TEXT, right=True)
        if not self.protocols:
            return
        for i, protocol in enumerate(self.protocols):
            key = "total_" + protocol if fleet else protocol
            x = 44 + i * 278
            self._text(x, y + 41, 258, protocol_badge(protocol), 24, t.MUTED)
            self._text(x, y + 76, 258, _pair(sessions.get(key), sessions.get(key + "_peak")), 28, bold=True)

    def _layout(self):
        t = _Theme
        y = self._events(self._overview(t.PAD) + t.GAP)
        y = self._heading(y, "Нагрузка и сессии", "Среднее / пик  ·  ресурсы в %")
        metrics_h = 130 if self.protocols else 54
        self._card(y, metrics_h)
        self._metrics(y + 27)
        y += metrics_h
        nodes = self.summary.get("nodes") or []
        clients = self.data.get("top_clients") or []
        y = self._heading(y, "Узлы", "Трафик за 7 дней / всего")
        node_h = metrics_h + 60 + t.GAP
        # A Telegram photo must fit width + height <= 10,000. Reserve room for
        # the client ranking and explicit overflow counts even on large fleets.
        budget = 10000 - t.WIDTH - y - 240
        node_limit = (budget - min(len(clients) * 54, budget // 2)) // node_h
        if not nodes:
            self._text(24, y + 22, 852, "Нет узлов", 27, t.MUTED)
            y += 44
        for node in nodes[:node_limit]:
            self._card(y, node_h - t.GAP)
            status, color = {
                "online": ("В сети", t.SUCCESS),
                "offline": ("Не в сети", t.DANGER),
            }.get(node.get("status"), ("Неизвестно", t.MUTED))
            self._text(44, y + 32, 365, node.get("name") or "—", 29, bold=True)
            self._text(420, y + 32, 146, status, 24, color, bold=True)
            traffic = " / ".join(human_bytes(node.get(key)) or "—" for key in ("period_traffic_bytes", "traffic_bytes"))
            self._text(570, y + 32, 286, traffic, 24, right=True)
            if self.draw:
                self.draw.line((44, y + 60, 856, y + 60), t.LINE)
            self._metrics(y + 87, node)
            y += node_h
        if len(nodes) > node_limit:
            self._text(24, y + 20, 852, f"Ещё узлов: {len(nodes) - node_limit}", 26, t.MUTED)
            y += 40
        y = self._heading(y, "Топ клиентов", "Трафик за 7 дней")
        if not clients:
            self._text(24, y + 22, 852, "Нет данных за период", 27, t.MUTED)
            return y + 44 + t.PAD
        client_limit = (10000 - t.WIDTH - y - t.PAD - 44) // 54
        maximum = max(c.get("traffic_bytes") or 0 for c in clients)
        for idx, client in enumerate(clients[:client_limit], 1):
            amount = client.get("traffic_bytes")
            self._text(24, y + 26, 54, idx, 25, t.MUTED)
            self._text(84, y + 26, 386, client.get("common_name") or "—")
            self._text(690, y + 26, 186, human_bytes(amount) or "—", 27, bold=True, right=True)
            if self.draw:
                self.draw.rounded_rectangle((488, y + 21, 678, y + 31), 5, t.LINE)
                if amount and amount > 0:
                    width = max(1, round(190 * amount / maximum))
                    self.draw.rounded_rectangle((488, y + 21, 488 + width, y + 31), 5, t.ACCENT)
            y += 54
        if len(clients) > client_limit:
            self._text(24, y + 22, 852, f"Ещё клиентов: {len(clients) - client_limit}", 26, t.MUTED)
            y += 44
        return y + t.PAD


def generate_weekly_image(report_data: dict[str, Any]) -> bytes:
    return NocWeeklyImageRenderer(report_data).render()
