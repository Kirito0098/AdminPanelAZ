"""Hub-виджет: меню, статус, трафик и заявки в одном сообщении.

Один виджет на пользователя. Вид переключается через ``chat_data`` — новых
сообщений при навигации не появляется. Действия, которым нужен отдельный экран
(конфиги, узлы, настройки), уходят в существующие обработчики бота.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import NodeStatus, TelegramWidget, User, UserAccessRequest
from app.services import telegram_bot_i18n as i18n
from app.services.protocols import protocol_badge
from app.services.telegram_api import (
    answer_widget_query,
    delete_message,
    send_widget,
)
from app.services.telegram_bot_handlers.base import is_admin, resolve_user
from app.services.telegram_bot_handlers.menu_matrix import action_available
from app.services.telegram_widgets.access_request import widgets_enabled
from app.services.telegram_widgets.common import apply_state, state_text
from app.services import telegram_bot_i18n_guest as guest_copy
from app.services.user_access_requests import guest_request, guest_request_status, pending_guest_request, pending_requests
from app.services.user_closed_access import access_label

logger = logging.getLogger(__name__)

KIND_HUB = "hub"
_VIEWS = frozenset(
    {
        "menu", "guide", "status", "traffic", "requests", "configs",
        "nodes", "more", "cidr", "warper", "awg2", "help", "link",
    }
)
_MAX_QUEUE = 4
_MAX_ROWS = 5
_KIND_CODES = {"new_user": "nu", "add_config": "ac", "extend_access": "ex"}

# Снимки, которые ходят на узел/Telegram, строятся вне bot-loop в своей сессии.
_SNAPSHOT_TIMEOUT_SECONDS = 15.0
_SNAPSHOT_KEYS = {"status": "st", "traffic": "tr", "configs": "cf", "warper": "wp", "awg2": "aw"}
_VIEW_FEATURE = {
    "nodes": "nodes",
    "cidr": "routing",
    "warper": "warper",
    "awg2": "awg2",
    "requests": "user_provisioning",
}

# HTML неизменен после отправки; всё изменяемое — в chatData. Кнопки рисуются
# из состояния (сервер присылает готовый список), поэтому один шаблон на все роли.
HUB_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
*{box-sizing:border-box}
body{background:var(--tg-theme-bg-color,#101012);margin:0;padding:8px 10px;color:var(--tg-theme-text-color,#f4f4f5);font:14px/1.35 system-ui,sans-serif;font-variant-numeric:tabular-nums}
p{margin:0}
button{color:inherit;background:none;border:0;font:inherit;min-height:44px;min-width:44px}
button:active{opacity:.7}
button:focus-visible{outline:2px solid var(--tg-theme-button-color,#ff873e);outline-offset:-2px}
.h,.item,.kv,.req,.nav,.kpi{display:flex;align-items:center;gap:8px}
.h{margin-bottom:6px;min-height:32px}
.h b{font-size:17px}
.h span,.sub,.kpi span,.rt{color:var(--tg-theme-hint-color,#aaaab4);font-size:12px}
.h span{margin-left:auto;text-align:right}
.h button{font-size:22px;color:var(--tg-theme-link-color,#ff873e)}
.list,.card,.nav button{background:var(--tg-theme-secondary-bg-color,#19191c);border-radius:12px;overflow:hidden}
.list+.list,.nav{margin-top:8px}
.item,.kv,.req{width:100%;padding:9px 12px;text-align:left}
.list>*+*{border-top:1px solid var(--tg-theme-section-separator-color,#303034)}
.item:active{background:rgba(127,127,127,.14)}
.ic{width:20px;text-align:center;flex:none;color:var(--tg-theme-link-color,#ff873e)}
.lb,.kv span,.kpi div,.nav button{flex:1;min-width:0}
.nm,.sub,.h span,.kv span,.kpi b{display:block;overflow-wrap:anywhere}
.nm,.ok,.no,.nav .primary{font-weight:600}
.rt{font-size:18px}
.badge,.ok,.nav .primary{background:var(--tg-theme-button-color,#ff873e);color:var(--tg-theme-button-text-color,#141415)}
.badge{border-radius:20px;min-width:22px;padding:0 6px;font-size:12px;line-height:22px;text-align:center;font-weight:600}
.card{padding:12px;margin-bottom:8px}
.kpi b{font-size:18px}
.kv b{text-align:right;max-width:65%;overflow-wrap:anywhere}
.ok,.no{border-radius:9px;padding:6px}
.no,.err{color:var(--tg-theme-destructive-text-color,#ff7575)}
.err{font-size:13px;margin-top:6px}
.err:empty{display:none}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
.grid .item{border-radius:11px;background:var(--tg-theme-secondary-bg-color,#19191c);font-size:13px;padding:10px 8px;gap:6px}
.grid .item:last-child:nth-child(odd){grid-column:span 2}
.grid .rt{display:none}
.grid .item:has(.badge){display:grid;grid-template-columns:1fr auto}
.grid .item:has(.badge) .lb{grid-area:2/1/3/3}
.item[data-a="a:connect"],.item[data-a="a:request_access"]{background:var(--tg-theme-button-color,#ff873e);color:var(--tg-theme-button-text-color,#141415)}
.item[data-a="a:connect"] span,.item[data-a="a:request_access"] span{color:inherit}
</style></head><body>
<div id="v"></div>
<p class="err" id="e" role="alert"></p>
<script>
(function () {
  var W = window.TelegramWidget;
  var ROOT = document.getElementById("v");
  var ERR = document.getElementById("e");
  var CLOSE = {nu: "доступ", ac: "конфиг", ex: "продление"};
  var MSG = {
    forbidden: "Нет прав",
    decided: "Заявка уже обработана",
    preset: "Нужен шаблон по умолчанию — откройте панель",
    unsupported: "Этот тип заявки — в панели",
    already_bound: "Этот Telegram уже привязан к другому аккаунту",
    invalid: "Не удалось: проверьте данные заявки",
    unknown: "Неизвестное действие",
    error: "Не удалось, попробуйте ещё раз"
  };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c];
    });
  }
  function state() {
    try { return JSON.parse((W && W.chatData) || "null") || {}; } catch (e) { return {}; }
  }
  function head(t, meta) {
    return '<div class="h"><b>' + esc(t) + '</b><span>' + esc(meta || "") + "</span></div>";
  }
  function kv(l, v) {
    return '<div class="kv"><span>' + esc(l) + "</span><b>" + esc(v) + "</b></div>";
  }
  var icons = {
    access:"M4 10H20V22H4ZM7 10V7A5 5 0 0 1 17 7V10M12 15V17",
    support_history:"M3 14V11A9 9 0 0 1 21 11V17Q21 21 14 21M3 11H7V17H3ZM17 11H21V17H17Z",
    connect:"M8 3V8M16 3V8M5 8H19V12A7 7 0 0 1 5 12ZM12 19V22",
    renew:"M20 9A9 9 0 1 0 20 16M20 3V9H14M12 7V12L15 14",
    subscribers:"M2 21V19Q2 14 9 14T16 19V21M13 7A4 4 0 1 1 5 7A4 4 0 1 1 13 7M17 4Q23 7 17 10M18 14Q22 15 22 20",
    summary:"M3 3H10V10H3ZM14 3H21V10H14ZM3 14H10V21H3ZM14 14H21V21H14Z",
    devices:"M13 17H2V3H20V7M6 21H11M9 17V21M15 10H22V22H15Z",
    guide:"M12 5Q7 2 2 5V20Q7 17 12 20Q17 17 22 20V5Q17 2 12 5V20",
    requests:"M3 4H21V20H3ZM3 13H8L10 16H14L16 13H21",
    status:"M2 12H7L10 3L14 21L17 12H22",
    configs:"M3 5H10L12 8H21V20H3ZM3 11H21",
    nodes:"M3 3H21V10H3ZM3 14H21V21H3ZM7 6H8M7 17H8",
    traffic:"M4 20V12M12 20V4M20 20V8",
    settings:"M3 6H8M12 6H21M3 17H14M18 17H21M8 4H12V8H8ZM14 15H18V19H14Z",
    more:"M5 12H5.1M12 12H12.1M19 12H19.1",
    help:"M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12M9 9A3 3 0 1 1 13 12L12 14M12 17H12.1",
    request_more_config:"M12 4V20M4 12H20",
    request_access:"M12 4V20M4 12H20",
    inbox:"M3 4H21V17H10L4 21V17H3ZM7 9H17M7 12H13",
    admin_chat:"M3 4H21V17H10L4 21V17H3Z",
    pay_request:"M2 5H22V19H2ZM2 10H22M6 15H9",
    redeem_unlock:"M12 10A5 5 0 1 1 10 7L16 1H22V6H19V9H16L14 11Z",
    link:"M10 14L14 10M8 11L5 14A4 4 0 0 0 11 20L14 17M10 7L13 4A4 4 0 0 1 19 10L16 13",
    portal:"M10 4H4V20H20V14M13 3H21V11M21 3L11 13"
  };
  function glyph(action, fallback) {
    var path = icons[action.slice(2)];
    return path ? '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" ' +
      'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="' + esc(path) + '"/></svg>' : esc(fallback);
  }
  function rowItem(icon, title, sub, action, right, badge) {
    return '<button class="item" data-a="' + esc(action) + '">' +
      '<span class="ic" aria-hidden="true">' + glyph(action, icon) + "</span>" +
      '<span class="lb"><span class="nm">' + esc(title) + "</span>" +
      (sub ? '<span class="sub">' + esc(sub) + "</span>" : "") + "</span>" +
      (badge || badge === 0 ? '<span class="badge">' + esc(badge) + "</span>" : "") +
      (right ? '<span class="rt">' + esc(right) + "</span>" : "") + "</button>";
  }
  function nav(extra) {
    return '<div class="nav">' + (extra || "") +
      '<button class="primary" data-a="r">Обновить</button>' +
      '<button data-a="v:menu">Меню</button></div>';
  }
  function guestLine(g) {
    if (g === "pending") { return "ожидает решения"; }
    if (g === "approved") { return "доступ выдан"; }
    if (g === "rejected") { return "заявка отклонена"; }
    if (g === "expired") { return "срок заявки истёк"; }
    if (g === "cancelled") { return "заявка отменена"; }
    return "заявки нет";
  }
  function menu(d) {
    var role = d.r === "admin" ? "Администратор" : d.r === "user" ? "Абонент" : "Добро пожаловать!";
    var primary = "", other = "";
    (d.m || []).forEach(function (it) {
      var a = it[2], sub = "", count = it[3];
      if (a === "r" || (d.g === "none" && a === "v:status")) { return; }
      if (a === "v:traffic" && d.u) { sub = d.u.usage; }
      if (a === "v:nodes" && d.ns) { sub = d.ns; }
      if (a === "v:status" || a === "a:access") { sub = d.u ? d.u.until : d.g ? guestLine(d.g) : ""; }
      if (a === "v:configs" && d.u) { count = d.u.c; }
      var item = rowItem(it[0], it[1], sub, a, "›", count || null);
      if (d.r === "admin") { primary += item; }
      else if (["a:portal","a:devices","a:support_history","v:more","v:help"].indexOf(a) >= 0) { other += item; }
      else { primary += item; }
    });
    return '<div class="h"><b>' + role + '</b><span>' + esc(d.n) + '</span>' +
      '<button data-a="r" aria-label="Обновить">↻</button></div>' +
      '<div class="' + (d.r === "admin" ? "grid" : "list") + '">' + primary + '</div>' +
      (other ? '<div class="list">' + other + '</div>' : "");
  }
  function status(d) {
    if (d.r === "guest") {
      return head("Статус заявки", "") +
        '<div class="list">' + kv("Заявка", d.reason || guestLine(d.g)) +
          (d.gi ? rowItem("×", "Отменить заявку", "", "a:cancel_request:" + d.gi, "›") : "") + "</div>" + nav();
    }
    if (d.r === "user") {
      return head("Мой доступ", d.n || "") +
        '<div class="card kpi"><div><b>' + esc(d.u ? d.u.c : 0) + "</b><span>конфигов</span></div>" +
        "<div><b>" + esc((d.u && d.u.until) || "—") + "</b><span>доступ</span></div></div>" + nav();
    }
    var s = d.st;
    if (!s) { return head("Статус", "") + '<p class="sub">Нет данных</p>' + nav(); }
    return head("Статус", s.node) +
      '<div class="card kpi"><div><b>' + esc(s.on) + "</b><span>онлайн</span></div>" +
      "<div><b>" + esc(s.cfg) + "</b><span>конфигов</span></div></div>" +
      '<div class="list">' + kv("OpenVPN", s.ovpn) + kv("WireGuard", s.wg) + kv("IP", s.ip) + "</div>" + nav();
  }
  function traffic(d) {
    var t = d.tr;
    if (!t) { return head("Трафик", "") + '<p class="sub">Нет данных</p>' + nav(); }
    var top = (t.top || []).map(function (it) {
      return kv((it.active ? "🟢 " : "⚪ ") + it.name, it.traffic);
    }).join("");
    return head("Трафик", t.node) +
      '<div class="card kpi"><div><b>' + esc(t.d1) + "</b><span>за 24 часа</span></div>" +
      "<div><b>" + esc(t.all) + "</b><span>всего</span></div></div>" +
      '<div class="list">' + kv("Клиентов", t.n) + kv("Онлайн", t.on) + top + "</div>" + nav();
  }
  function requests(d) {
    var q = d.q || [];
    if (!q.length) {
      return head("Заявки", "нет") + '<p class="sub">Ожидающих заявок нет</p>' + nav();
    }
    var rows = q.map(function (it) {
      return '<div class="req"><span class="lb"><span class="nm">' + esc(it.n) + "</span>" +
        '<span class="sub">' + esc(CLOSE[it.k] || "") + " · " + esc(it.m) + ' мин</span></span>' +
        '<button aria-label="Открыть заявку ' + esc(it.n) + '" data-a="q:view:' + it.i + '">Открыть</button></div>';
    }).join("");
    return head("Заявки", "Показано · " + q.length) + '<div class="list">' + rows + "</div>" +
      nav('<button data-a="a:requests">Все заявки</button>');
  }
  function configs(d) {
    var c = d.cf;
    if (!c && d.u && d.u.c) {
      return head("Конфиги", "") + '<p class="sub">Список не загрузился. Нажмите «Обновить».</p>' + nav();
    }
    if (!c || !c.c || !c.c.length) {
      return head("Конфиги", "") + '<p class="sub">У вас пока нет конфигураций VPN. Откройте «Устройства», чтобы запросить конфигурацию.</p>' + nav();
    }
    var rows = c.c.map(function (it) {
      return (d.ro ? '<div class="item">' : '<button class="item" data-a="a:cfg:' + it.i + '">') +
        '<span class="ic">📄</span>' +
        '<span class="lb"><span class="nm">' + esc(it.n) + '</span>' +
        '<span class="sub">' + esc(it.p) + " · " + esc(it.t) + '</span>' +
        '<span class="sub">' + esc(it.nd) + (it.d ? " · до " + esc(it.d) : "") + "</span></span>" +
        (d.ro ? '</div>' : '<span class="rt">›</span></button>');
    }).join("");
    var more = c.n > c.c.length
      ? '<p class="sub" style="padding:6px 2px">Показаны ' + c.c.length + " из " + c.n + "</p>" : "";
    return head("Конфиги", c.n + " шт") + '<div class="list">' + rows + "</div>" + more +
      '<div class="nav">' + (d.ro ? '' : '<button data-a="a:configs">Все конфиги</button>') +
      '<button data-a="v:menu">← Меню</button></div>';
  }
  function cidr(d) {
    var c = d.cd;
    if (!c) { return head("CIDR", "") + '<p class="sub">Нет данных</p>' + nav(); }
    return head("CIDR") + '<div class="list">' +
      kv("Всего CIDR", c.t) + kv("Обновление", c.s) + kv("Обновлено", c.f) +
      kv("Задача", c.a) + kv("Компиляция", c.c) + kv("Деплой", c.d) + "</div>" + nav();
  }
  function warper(d) {
    var w = d.wp;
    if (!w) { return head("WARP", "") + '<p class="sub">Нет данных</p>' + nav(); }
    return head("WARP", w.n) + '<div class="list">' +
      kv("Хост", w.h) + kv("Статус", w.s) + "</div>" + nav();
  }
  function awg2(d) {
    var a = d.aw;
    if (!a) { return head("AWG 2.0", "") + '<p class="sub">Нет данных</p>' + nav(); }
    if (!a.i) {
      return head("AWG 2.0", a.n) + '<div class="list">' + kv("Установлен", "нет") + "</div>" + nav();
    }
    var top = (a.t || []).map(function (it) {
      return kv(it.n, "↓" + it.rx + " ↑" + it.tx);
    }).join("");
    return head("AWG 2.0", a.n) +
      '<div class="card kpi"><div><b>' + esc(a.on) + "</b><span>онлайн</span></div>" +
      "<div><b>" + esc(a.pe) + "</b><span>пиров</span></div></div>" +
      '<div class="list">' + kv("Интерфейсы", a.if) + top + "</div>" + nav();
  }
  function listView(title, meta, items) {
    var rows = (items || []).map(function (it) {
      return rowItem(it[0], it[1], "", it[2], "", it[3] || "");
    }).join("");
    return head(title, meta) + '<div class="list">' + rows + "</div>" + nav();
  }
  function more(d) { return listView("Ещё", "админ", d.mm); }
  function help(d) { return listView("Помощь", "/help", d.hm); }
  function link(d) {
    if (d.r !== "guest") {
      return head("Привязка Telegram", "") + '<div class="list">' +
        kv("Статус", "Telegram уже привязан") + "</div>" + nav();
    }
    return head("Привязка Telegram", "") + '<div class="list">' +
      kv("Команда", "/link КОД") + kv("Код", "Мой профиль → Telegram") + "</div>" + nav();
  }
  function nodes(d) {
    var c = d.nl;
    if (!c || !c.c || !c.c.length) {
      return head("Узлы", "") + '<p class="sub">Узлов нет</p>' + nav();
    }
    var icons = {
    access:"M4 10H20V22H4ZM7 10V7A5 5 0 0 1 17 7V10M12 15V17",
    support_history:"M3 14V11A9 9 0 0 1 21 11V17Q21 21 14 21M3 11H7V17H3ZM17 11H21V17H17Z",
    connect:"M8 3V8M16 3V8M5 8H19V12A7 7 0 0 1 5 12ZM12 19V22",
    renew:"M20 9A9 9 0 1 0 20 16M20 3V9H14M12 7V12L15 14",
    subscribers:"M2 21V19Q2 14 9 14T16 19V21M13 7A4 4 0 1 1 5 7A4 4 0 1 1 13 7M17 4Q23 7 17 10M18 14Q22 15 22 20",
    summary:"M3 3H10V10H3ZM14 3H21V10H14ZM3 14H10V21H3ZM14 14H21V21H14Z",
    devices:"M13 17H2V3H20V7M6 21H11M9 17V21M15 10H22V22H15Z",
    guide:"M12 5Q7 2 2 5V20Q7 17 12 20Q17 17 22 20V5Q17 2 12 5V20",on: "🟢", off: "🔴", unk: "🟡"};
    var labels = {on: "в сети", off: "не в сети", unk: "неизвестно"};
    var rows = c.c.map(function (it) {
      return rowItem(icons[it.s] || icons.unk, it.n,
        labels[it.s] || labels.unk, "a:nd:" + it.i, it.a ? "★" : "›");
    }).join("");
    var more = c.n > c.c.length
      ? '<p class="sub" style="padding:6px 2px">Показаны ' + c.c.length + " из " + c.n + "</p>" : "";
    return head("Узлы", c.n + " шт") + '<div class="list">' + rows + "</div>" + more +
      '<div class="nav"><button data-a="a:nodes">Все узлы</button>' +
      '<button data-a="v:menu">← Меню</button></div>';
  }
  function render() {
    var d = state();
    var v = d.v || "menu";
    if (v === "status") { ROOT.innerHTML = status(d); }
    else if (v === "guide") { ROOT.innerHTML = head("Как подключиться","") + '<p>' + esc(d.guide) + '</p>' + nav(); }
    else if (v === "traffic") { ROOT.innerHTML = traffic(d); }
    else if (v === "requests") { ROOT.innerHTML = requests(d); }
    else if (v === "configs") { ROOT.innerHTML = configs(d); }
    else if (v === "nodes") { ROOT.innerHTML = nodes(d); }
    else if (v === "more") { ROOT.innerHTML = more(d); }
    else if (v === "cidr") { ROOT.innerHTML = cidr(d); }
    else if (v === "warper") { ROOT.innerHTML = warper(d); }
    else if (v === "awg2") { ROOT.innerHTML = awg2(d); }
    else if (v === "help") { ROOT.innerHTML = help(d); }
    else if (v === "link") { ROOT.innerHTML = link(d); }
    else { ROOT.innerHTML = menu(d); }
    bind();
  }
  function bind() {
    var els = document.querySelectorAll("[data-a]");
    for (var i = 0; i < els.length; i++) { els[i].addEventListener("click", tap); }
  }
  function ask(a) {
    if (!W) { return; }
    ERR.textContent = "";
    W.request(a).then(function (r) {
      var d = null;
      try { d = JSON.parse(r.result || "null"); } catch (e) {}
      if (d && d.e) { ERR.textContent = MSG[d.e] || MSG.unknown; }
    }, function (e) {
      if (!e) { return; }
      if (e.code === "BUSY") { return; }
      ERR.textContent = e.code === "RATE_LIMITED" ? "Попробуйте через пару секунд" : "Не удалось";
    });
  }
  function tap(ev) {
    var a = ev.currentTarget.getAttribute("data-a");
    if (a) { ask(a); }
  }

  if (W) { W.onEvent("chatDataChanged", render); }
  render();
  if (W && W.ready) { W.ready(); }
  var d0 = state();
  if (W && d0.v && d0.v !== "menu") { W.request("r").then(function () {}, function () {}); }
})();
</script>
</body></html>"""


# Keep the inline document small without compressing spaces inside labels.
HUB_HTML = "".join(line.strip() for line in HUB_HTML.splitlines())


def _role(user: User | None) -> str:
    if user is None:
        return "guest"
    return "admin" if is_admin(user) else "user"


def _view_enabled(view: str) -> bool:
    key = _VIEW_FEATURE.get(view)
    return True if key is None else _feature_on(key)


def _view_allowed(role: str, view: str) -> bool:
    if view == "guide":
        return role == "guest"
    if view in ("menu", "status", "help", "link"):
        return True
    if view == "traffic":
        return role in ("admin", "user")
    if view == "configs":
        return role == "user"
    if view == "more":
        return role == "admin"
    if view in _VIEW_FEATURE:
        return role == "admin" and _view_enabled(view)
    return False


def _pending_count(db: Session) -> int:
    return pending_requests(db).count()


def _guest_status(db: Session, telegram_id: str) -> str:
    return guest_request_status(guest_request(db, telegram_id))


def _queue_snapshot(db: Session) -> list[dict]:
    rows = pending_requests(db).order_by(UserAccessRequest.created_at.asc()).limit(_MAX_QUEUE).all()
    now = datetime.utcnow()
    items: list[dict] = []
    for row in rows:
        name = (row.telegram_username or row.telegram_name or row.telegram_id or "").strip()
        created = row.created_at or now
        minutes = max(0, int((now - created).total_seconds() // 60))
        items.append(
            {
                "i": row.id,
                "n": name[:18],
                "k": _KIND_CODES.get(row.request_type, "nu"),
                "m": minutes,
            }
        )
    return items


def _status_snapshot(db: Session, user: User) -> dict | None:
    from app.services.telegram_bot_data import build_dashboard_summary

    try:
        summary = build_dashboard_summary(db, user)
    except Exception:  # noqa: BLE001 — статус не должен ломать меню
        logger.warning("telegram hub: status snapshot failed", exc_info=True)
        return None
    return {
        "node": str(summary["node_name"]),
        "cfg": summary["total_configs"],
        "on": summary["connected_openvpn"] + summary["connected_wireguard"],
        "ovpn": summary["connected_openvpn"],
        "wg": summary["connected_wireguard"],
        "ip": summary["server_ip"] or "—",
    }


def _traffic_view(db: Session, user: User) -> dict | None:
    from app.services.telegram_bot_handlers.traffic import traffic_snapshot

    snapshot, _reason = traffic_snapshot(db, user, top_limit=3)
    if snapshot is None:
        return None
    return {
        "node": snapshot["node"],
        "n": snapshot["count"],
        "on": snapshot["active"],
        "d1": snapshot["traffic_1d"],
        "all": snapshot["total_all"],
        "top": snapshot["top"],
    }


def _user_summary(db: Session, user: User) -> dict:
    from app.services.telegram_bot_data import list_user_configs

    from app.services.traffic_limit import human_bytes
    from app.services.user_traffic_limit import user_consumed_bytes

    limit = getattr(user, "traffic_limit_bytes", None)
    usage = f"{human_bytes(user_consumed_bytes(user))} из {human_bytes(limit)}" if limit else ""
    return {
        "usage": usage,
        "c": len(list_user_configs(db, user)),
        "until": access_label(user),
    }


def _configs_view(db: Session, user: User) -> dict | None:
    from app.services.telegram_bot_data import list_user_configs, node_labels
    from app.services.telegram_bot_handlers.traffic import traffic_by_client
    from app.services.traffic_limit import human_bytes

    configs = list_user_configs(db, user)
    if not configs:
        return None
    traffic = traffic_by_client(db, user)
    labels = node_labels(db, {config.node_id for config in configs})
    items: list[dict] = []
    for config in configs[:_MAX_ROWS]:
        expiry = getattr(config, "expires_at", None) or getattr(
            config, "cert_expires_at", None
        )
        items.append(
            {
                "i": config.id,
                "n": (config.client_name or "")[:18],
                "p": protocol_badge(str(config.vpn_type.value)),
                "nd": str(labels.get(config.node_id, config.node_id))[:14],
                "d": expiry.strftime("%d.%m.%y") if isinstance(expiry, datetime) else "",
                "t": human_bytes(traffic.get((config.node_id, (config.client_name or "").lower()), 0)) or "0 Б",
            }
        )
    return {"n": len(configs), "c": items}


def _nodes_view(db: Session) -> dict | None:
    from app.services.node_manager import get_active_node_id
    from app.services.telegram_bot_handlers.nodes import _list_nodes

    nodes = _list_nodes(db)
    if not nodes:
        return None
    active_id = get_active_node_id(db)
    status_code = {
        NodeStatus.online: "on",
        NodeStatus.offline: "off",
    }
    return {
        "n": len(nodes),
        "c": [
            {
                "i": node.id,
                "n": (node.name or "")[:16],
                "s": status_code.get(node.status, "unk"),
                "a": 1 if node.id == active_id else 0,
            }
            for node in nodes[:_MAX_ROWS]
        ],
    }


def _feature_on(key: str) -> bool:
    from app.services.feature_guards import get_feature_service

    try:
        return get_feature_service().is_enabled(key)
    except Exception:  # noqa: BLE001 — меню не падает из-за чтения тоглов
        logger.warning("telegram hub: feature %s check failed", key, exc_info=True)
        return False


def _accept_requests(db: Session) -> bool:
    from app.services.user_access_requests import _accept_requests as accept

    return accept(db)


def _short_ts(value: object) -> str:
    text = str(value or "—").replace("T", " ")
    return text[:16]


def _cidr_view(db: Session) -> dict | None:
    from app.services.tg_mini_status import build_cidr_status_payload

    try:
        data = build_cidr_status_payload(db)
    except Exception:  # noqa: BLE001 — вид не должен ронять меню
        logger.warning("telegram hub: CIDR snapshot failed", exc_info=True)
        return None
    compile_payload = data.get("last_compile") or {}
    deploy_payload = data.get("last_deploy") or {}
    return {
        "t": data.get("total_cidrs", 0),
        "s": _short_ts(data.get("last_refresh_status")),
        "f": _short_ts(data.get("last_refresh_finished")),
        "a": _short_ts(data.get("active_task")),
        "c": _short_ts(compile_payload.get("finished_at") or compile_payload.get("started_at")),
        "d": _short_ts(deploy_payload.get("status") or deploy_payload.get("finished_at")),
    }


def _warper_view(db: Session) -> dict | None:
    from app.services.tg_mini_status import build_warper_status_payload

    try:
        payload = build_warper_status_payload(db)
    except Exception:  # noqa: BLE001
        logger.warning("telegram hub: WARP snapshot failed", exc_info=True)
        return None
    return {
        "n": str(payload.get("node_name") or "—"),
        "h": str(payload.get("node_host") or "—"),
        "s": str(payload.get("status") or "—"),
    }


def _awg2_view(db: Session) -> dict | None:
    from app.services.tg_mini_status import build_awg2_status_payload

    try:
        payload = build_awg2_status_payload(db)
    except Exception:  # noqa: BLE001
        logger.warning("telegram hub: AWG2 snapshot failed", exc_info=True)
        return None
    return {
        "i": 1 if payload.get("installed") else 0,
        "n": str(payload.get("node_name") or "—"),
        "on": payload.get("online_count", 0),
        "pe": payload.get("peer_count", 0),
        "if": str(payload.get("ifaces_summary") or "—")[:24],
        "t": [
            {"n": str(row.get("name") or "")[:14], "rx": row.get("rx"), "tx": row.get("tx")}
            for row in (payload.get("top_traffic") or [])[:3]
        ],
    }


def _help_items(db: Session, role: str, *, guest_status: str = "none") -> list[list[str]]:
    from html import unescape

    from app.services.telegram_bot_commands import FEATURE_BY_COMMAND

    commands = {"admin": i18n.BOT_COMMANDS_ADMIN, "user": i18n.BOT_COMMANDS_USER}.get(role, i18n.BOT_COMMANDS_PUBLIC)
    # The widget is already the help screen. /config needs an argument typed in chat.
    destinations = {
        "start": ("🏠", "a:home"),
        "status": ("📊", "a:access" if role == "user" else "v:status"),
        "requests": ("📥", "v:requests"),
        "inbox": ("✉️", "a:inbox"),
        "configs": ("📁", "a:configs"),
        "myconfigs": ("📁", "v:configs"),
        "config": ("🔍", "a:configs" if role == "admin" else "v:configs"),
        "traffic": ("📈", "v:traffic"),
        "nodes": ("🖥", "v:nodes"),
        "cidr": ("🗂", "v:cidr"),
        "warper": ("🌐", "v:warper"),
        "awg2": ("🛡️", "v:awg2"),
        "unlock": ("🎟", "a:unlock"),
        "portal": ("🔗", "a:portal"),
        "settings": ("⚙️", "a:settings"),
        "admin": ("✉️", "a:admin_chat"),
        "link": ("🔗", "v:link"),
    }
    # Keep labels short enough for chat_data, including a long username.
    short = {
        "start": "меню", "status": "статус" if role == "admin" else "доступ",
        "requests": "заявки", "inbox": "обращения", "configs": "конфиги", "config": "поиск",
        "traffic": "трафик", "nodes": "узлы", "cidr": "списки", "warper": "AZ-WARP",
        "awg2": "AWG 2.0", "unlock": "ключи", "portal": "портал", "settings": "настройки",
        "link": "привязка",
    }
    items = []
    for command, description in commands:
        if command == "link" and role != "guest":
            continue
        feature = FEATURE_BY_COMMAND.get(command)
        if command not in destinations or (feature and not _feature_on(feature)):
            continue
        icon, target = destinations[command]
        args = unescape(i18n.HELP_ARGUMENTS.get(command, ""))
        items.append([icon, f"/{command}{args} — {short.get(command, description)}", target])
    if role == "guest" and guest_status == "pending":
        items.append(["📋", "Статус заявки", "v:status"])
    elif role == "guest" and _accept_requests(db):
        items.append(["📝", "Получить доступ", "a:request_access"])
    return items


def _more_items() -> list[list[str]]:
    items: list[list[str]] = []
    if _view_enabled("cidr"):
        items.append(["🗂", "CIDR", "v:cidr"])
    if _view_enabled("warper"):
        items.append(["🌐", "WARP", "v:warper"])
    if _view_enabled("awg2"):
        items.append(["🛡️", "AWG 2.0", "v:awg2"])
    if _feature_on("unlock_codes"):
        items.append(["🎟", "Коды доступа", "a:unlock"])
    items.append(["❓", "Помощь", "v:help"])
    return items


def _menu_items(
    db: Session, role: str, pending: int, *, guest_status: str = "none"
) -> list[list[str | int]]:
    items: list[list[str | int]] = []
    if role == "admin":
        if _view_enabled("requests"):
            items.append(["📥", "Заявки", "v:requests", pending])
        if _feature_on("user_messaging"):
            from app.services.user_messages import unread_total

            items.append(["✉️", "Обращения", "a:inbox", unread_total(db)])
        items.append(["📊", "Сводка", "a:summary"])
        if _feature_on("user_provisioning"):
            items.append(["👥", "Абоненты", "a:subscribers"])
        items.append(["📊", "Статус", "v:status"])
        items.append(["📁", "Конфиги", "a:configs"])
        if _view_enabled("nodes"):
            items.append(["🖥", "Узлы", "v:nodes"])
        items.append(["📈", "Трафик", "v:traffic"])
        items.append(["⚙️", "Настройки", "a:settings"])
        if _feature_on("client_portal"):
            items.append(["🔗", "Портал", "a:portal"])
        items.append(["⋯", "Ещё", "v:more"])
    elif role == "user":
        items = []
        if _feature_on("qr_downloads"):
            items.append(["🔌", "Подключить VPN", "a:connect"])
        items += [
            ["🔐", "Мой доступ", "a:access"],
            ["📁", "Мои конфиги", "v:configs"],
            ["📈", "Трафик", "v:traffic"],
            ["🎟", "Продлить", "a:renew"],
            ["📱", "Устройства", "a:devices"],
        ]
        if _feature_on("client_portal"):
            items.append(["🔗", "Портал", "a:portal"])
        if _feature_on("user_messaging"):
            items.append(["✉️", "Поддержка", "a:support_history"])
    else:
        if guest_status != "pending" and _accept_requests(db):
            items.append(["📝", "Получить доступ", "a:request_access"])
        items.append(["📋", "Статус заявки", "v:status"])
        items.append(["🔗", "Привязать Telegram", "v:link"])
        items.append(["ℹ️", guest_copy.BTN_HOW, "v:guide"])
        items.append(["🔄", "Обновить статус", "r"])
    items.append(["❓", "Помощь", "v:help"])
    return items


def _new_session():
    from app.database import SessionLocal

    return SessionLocal()


async def _session_snapshot(
    builder: Callable[[Session, User | None], dict | None], user_id: int | None
) -> dict | None:
    """Построить снимок вне bot-loop в отдельной короткой сессии с таймаутом."""
    from app.services.long_task_executor import run_long_task

    def _work() -> dict | None:
        with _new_session() as session:
            user = session.get(User, user_id) if user_id is not None else None
            return builder(session, user)

    try:
        return await asyncio.wait_for(run_long_task(_work), timeout=_SNAPSHOT_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning("telegram hub: snapshot timed out after %ss", _SNAPSHOT_TIMEOUT_SECONDS)
        return None
    except Exception:  # noqa: BLE001 — снимок не должен ронять меню
        logger.warning("telegram hub: snapshot failed", exc_info=True)
        return None


def _network_builder(role: str, view: str) -> Callable[[Session, User | None], dict | None] | None:
    if view == "status" and role == "admin":
        return _status_snapshot
    if view == "traffic" and role in ("admin", "user"):
        return _traffic_view
    if view == "configs" and role == "user":
        return _configs_view
    if view == "warper" and role == "admin":
        return lambda session, _user: _warper_view(session)
    if view == "awg2" and role == "admin":
        return lambda session, _user: _awg2_view(session)
    return None


async def build_state(db: Session, *, telegram_id: str, view: str = "menu") -> dict:
    user = resolve_user(db, str(telegram_id))
    role = _role(user)
    # A refresh can refer to a view opened before a role or module changed.
    if not _view_allowed(role, view):
        view = "menu"
    state: dict = {"v": view, "r": role}
    if user is not None:
        state["n"] = user.username
    pending = 0
    if role == "admin":
        if view == "menu" and _view_enabled("nodes"):
            from app.models import Node

            statuses = db.query(Node.status).all()
            if statuses:
                online = sum(row[0] == NodeStatus.online for row in statuses)
                state["ns"] = f"В сети {online} из {len(statuses)}"
        if view == "menu" and _view_enabled("requests"):
            pending = _pending_count(db)
        if view == "requests":
            state["q"] = _queue_snapshot(db)
        if view == "nodes":
            snapshot = _nodes_view(db)
            if snapshot is not None:
                state["nl"] = snapshot
        if view == "more":
            state["mm"] = _more_items()
        if view == "cidr":
            snapshot = _cidr_view(db)
            if snapshot is not None:
                state["cd"] = snapshot
    elif role == "user":
        if user is not None:
            state["u"] = _user_summary(db, user)
            if view == "configs" and not _feature_on("qr_downloads"):
                state["ro"] = 1
    else:
        state["g"] = _guest_status(db, telegram_id)
        if view == "guide":
            intro = guest_copy.STATUS["pending"] if state["g"] == "pending" else (
                guest_copy.OPEN if _accept_requests(db) else guest_copy.CLOSED
            )
            state["guide"] = " ".join((intro, guest_copy.LINK, guest_copy.HOW))
        if view == "status" and state["g"] == "rejected":
            if reason := guest_copy.rejection_reason(guest_request(db, telegram_id)):
                state["reason"] = reason
        if view == "status" and state["g"] == "pending":
            pending_item = pending_guest_request(db, telegram_id)
            if pending_item:
                state["gi"] = pending_item.id
    if view == "menu":
        state["m"] = _menu_items(db, role, pending, guest_status=state.get("g", "none"))
    if view == "help":
        state["hm"] = _help_items(db, role, guest_status=state.get("g", "none"))

    builder = _network_builder(role, view)
    if builder is not None and user is not None:
        db.commit()  # снимок с узла строится в отдельной сессии, без нашей транзакции
        snapshot = await _session_snapshot(builder, user.id)
        if snapshot is not None:
            state[_SNAPSHOT_KEYS[view]] = snapshot
    return state


def _latest_hub(db: Session, telegram_id: str) -> TelegramWidget | None:
    return (
        db.query(TelegramWidget)
        .filter(
            TelegramWidget.kind == KIND_HUB,
            TelegramWidget.telegram_id == str(telegram_id),
        )
        .order_by(TelegramWidget.id.desc())
        .first()
    )


async def send_hub(
    db: Session,
    *,
    bot_token: str,
    chat_id: str | int,
    telegram_id: str,
    reply_markup: dict | None = None,
    view: str = "menu",
) -> bool:
    """Отправить hub заново (старое сообщение убираем); False — фолбэк на текст."""
    if not bot_token or not widgets_enabled():
        return False
    if view not in _VIEWS:
        view = "menu"
    elif view != "menu":
        user = resolve_user(db, str(telegram_id))
        if not _view_allowed(_role(user), view):
            view = "menu"
    new_state = state_text(await build_state(db, telegram_id=str(telegram_id), view=view))
    old = _latest_hub(db, str(telegram_id))
    old_row_id = old.id if old is not None else None
    old_chat_id = old.chat_id if old is not None else None
    old_message_id = old.message_id if old is not None else None
    db.commit()  # отправка и удаление карточки — без открытой read-транзакции

    message = await send_widget(
        bot_token,
        chat_id,
        html=HUB_HTML,
        caption=i18n.WIDGET_HUB_CAPTION,
        chat_data=new_state,
        reply_markup=reply_markup,
    )
    message_id = message.get("message_id") if isinstance(message, dict) else None
    if not message_id:
        logger.warning("telegram hub: sendWidget failed, falling back to text menu")
        return False
    if old_row_id is not None and old_chat_id is not None and old_message_id is not None:
        if await delete_message(bot_token, old_chat_id, old_message_id):
            old_row = db.get(TelegramWidget, old_row_id)
            if old_row is not None:
                db.delete(old_row)
    db.add(
        TelegramWidget(
            chat_id=str(chat_id),
            message_id=int(message_id),
            telegram_id=str(telegram_id),
            kind=KIND_HUB,
            ref_id=None,
            last_state=new_state,
        )
    )
    try:
        db.commit()
    except Exception:  # noqa: BLE001 — меню откроется, просто не обновится
        logger.exception("telegram hub: row save failed")
        db.rollback()
    return True


def _current_view(row: TelegramWidget) -> str:
    try:
        state = json.loads(row.last_state or "{}")
    except ValueError:
        return "menu"
    view = str(state.get("v") or "menu")
    return view if view in _VIEWS else "menu"


async def _set_view(
    db: Session,
    row: TelegramWidget,
    *,
    view: str,
    bot_token: str,
) -> None:
    new_state = state_text(await build_state(db, telegram_id=row.telegram_id, view=view))
    await apply_state(db, row, bot_token=bot_token, new_state=new_state)


def _allowed_actions(db: Session, _user: User | None, role: str) -> set[str]:
    if role == "guest":
        actions = {"help", "home", "link_code"}
        if _accept_requests(db):
            actions.add("request_access")
        return actions
    if role == "admin":
        candidates = {
            "configs",
            "requests",
            "summary",
            "subscribers",
            "inbox",
            "settings",
            "more",
            "help",
            "home",
            "nodes",
            "cidr",
            "warper",
            "awg2",
            "unlock",
            "portal",
        }
        return {
            action
            for action in candidates
            if action_available(action, is_admin=True, feature_on=_feature_on)
        }
    candidates = {
        "access",
        "renew",
        "devices",
        "help",
        "home",
        "request_more_config",
        "pay_request",
        "portal",
        "redeem_unlock",
        "admin_chat",
    }
    if _feature_on("qr_downloads"):
        candidates.update(("connect", "configs"))
    if _feature_on("user_messaging"):
        candidates.add("support_history")
    return {
        action
        for action in candidates
        if action_available(action, is_admin=False, feature_on=_feature_on)
    }


def _profile(from_user: dict) -> tuple[str, str]:
    username = str(from_user.get("username") or "").strip()
    name = " ".join(
        str(part).strip()
        for part in (from_user.get("first_name"), from_user.get("last_name"))
        if part
    ).strip()
    return username, name


async def _run_action(
    db: Session,
    row: TelegramWidget,
    query: dict,
    action: str,
    *,
    mini_app_url: str,
    request_id: int | None = None,
) -> None:
    from app.services.telegram_bot import _build_context
    from app.services.telegram_bot_handlers.menu import _dispatch_action

    username, name = _profile(query.get("from") or {})
    chat_id: int | str = int(row.chat_id) if str(row.chat_id).isdigit() else row.chat_id
    ctx = _build_context(
        db,
        chat_id=chat_id,
        telegram_user_id=str(row.telegram_id),
        mini_app_url=mini_app_url,
        telegram_username=username,
        telegram_name=name,
    )
    if action.startswith("cancel_request:"):
        await _dispatch_action(ctx, "cancel_request", argument=int(action.split(":")[1]))
        return
    if action == "request_card" and request_id is not None:
        await _dispatch_action(ctx, "request_card", argument=request_id)
        return
    if action == "requests":
        # Explicit page 0 opens the complete queue instead of reopening this widget.
        await _dispatch_action(ctx, action, argument=0)
        return
    if action == "portal":
        from app.services.telegram_bot_handlers.portal import handle_portal

        await handle_portal(ctx)
        return
    if action.startswith("cfg:") and action[4:].isdigit():
        from app.services.telegram_bot_handlers.configs import handle_config_callback

        await handle_config_callback(ctx, int(action[4:]))
        return
    if action.startswith("nd:") and action[3:].isdigit():
        from app.services.telegram_bot_handlers.nodes import handle_node_detail

        await handle_node_detail(ctx, int(action[3:]))
        return
    await _dispatch_action(ctx, action)


async def handle_query(
    db: Session,
    row: TelegramWidget,
    query: dict,
    *,
    bot_token: str,
    mini_app_url: str = "",
) -> None:
    query_id = str(query.get("id") or "")
    if not query_id:
        return
    data = str(query.get("data") or "").strip()
    user = resolve_user(db, str(row.telegram_id))

    async def answer(payload: str | None = None) -> None:
        if bot_token:
            if db.in_transaction():
                db.commit()
            await answer_widget_query(bot_token, query_id, data=payload)

    if data == "r":
        await answer(json.dumps({"ok": 1}, separators=(",", ":")))
        await _set_view(db, row, view=_current_view(row), bot_token=bot_token)
        return

    if data.startswith("v:"):
        view = data[2:] or "menu"
        if view not in _VIEWS or not _view_allowed(_role(user), view):
            await answer(json.dumps({"e": "forbidden"}, separators=(",", ":")))
            return
        await answer(json.dumps({"ok": 1}, separators=(",", ":")))
        await _set_view(db, row, view=view, bot_token=bot_token)
        return

    if data.startswith("a:"):
        action = data[2:]
        role = _role(user)
        prefixed_ok = (
            action.startswith("cfg:") and (role == "admin" or (role == "user" and _feature_on("qr_downloads")))
        ) or (action.startswith("nd:") and role == "admin" and _feature_on("nodes"))
        if role == "guest" and action.startswith("cancel_request:"):
            ref = action.removeprefix("cancel_request:")
            prefixed_ok = len(ref) <= 18 and ref.isascii() and ref.isdecimal()
        if not prefixed_ok and action not in _allowed_actions(db, user, role):
            await answer(json.dumps({"e": "forbidden"}, separators=(",", ":")))
            return
        await answer(json.dumps({"ok": 1}, separators=(",", ":")))
        if action == "home":
            from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows
            from app.services.user_messages import leave_chat_mode

            reset_user_flows(str(row.telegram_id))
            if user is not None:
                leave_chat_mode(db, user)
            await _set_view(db, row, view="menu", bot_token=bot_token)
            return
        try:
            await _run_action(db, row, query, action, mini_app_url=mini_app_url)
        except Exception:  # noqa: BLE001 — действие не должно ронять виджет
            logger.exception("telegram hub: action %s failed", action)
        await _set_view(db, row, view=_current_view(row), bot_token=bot_token)
        return

    if data.startswith("q:"):
        parts = data.split(":", 2)
        # Даже кнопки старого виджета ведут только в карточку. Проверку срока
        # и состояния заявки выполняет handle_request_card по актуальной БД.
        if (len(parts) != 3 or parts[1] not in ("view", "a", "r")
                or not parts[2].isascii() or not parts[2].isdecimal() or len(parts[2]) > 18):
            await answer(json.dumps({"e": "unknown"}, separators=(",", ":")))
            return
        if user is None or not _view_allowed(_role(user), "requests"):
            await answer(json.dumps({"e": "forbidden"}, separators=(",", ":")))
            return
        try:
            await _run_action(db, row, query, "request_card", mini_app_url=mini_app_url, request_id=int(parts[2]))
        except Exception:  # noqa: BLE001 — ошибка доставки карточки не должна ломать меню
            logger.exception("telegram hub: request card failed")
            await answer('{"e":"error"}')
            return
        await answer('{"ok":1}')
        return

    await answer(json.dumps({"e": "unknown"}, separators=(",", ":")))
