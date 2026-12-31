"""Russian UI strings for the Telegram bot (single-locale dictionary)."""

from __future__ import annotations

# Protocol names live in one place; badges and module labels must not drift.
from app.services import telegram_bot_i18n_admin as admin_text, telegram_bot_i18n_guest as guest_text
from app.services.protocols import PROTOCOL_MODULE_LABELS as VPN_TYPE_LABELS

# --- Shared helpers ---


def on_off(value: bool) -> str:
    return "ВКЛ" if value else "ВЫКЛ"


def yes_no(value: bool) -> str:
    return "✅" if value else "❌"


def token_set(value: bool) -> str:
    return "задан" if value else "не задан"


def webhook_registered(value: bool) -> str:
    return "зарег." if value else "нет"


def interactive_on_off(value: bool) -> str:
    return "вкл" if value else "выкл"


def settings_root_webhook_state(webhook_set_at: str) -> str:
    if webhook_set_at:
        return f"зарегистрирован ({webhook_set_at})"
    return "не зарегистрирован"


def settings_root_secret_state(webhook_secret_set: bool) -> str:
    if webhook_secret_set:
        return "задан (header при наличии проверяется)"
    return "не задан"


# --- Protocol labels ---


def vpn_type_label(value: str | None) -> str:
    """Человеческое имя протокола вместо enum из базы."""
    from app.services.protocols import normalize_protocol

    key = normalize_protocol(value)
    return VPN_TYPE_LABELS.get(key, value or "—")


# --- Common ---

UNLINKED = (
    "Аккаунт Telegram не привязан к панели.\n\n"
    "1. Войдите в панель → <b>Мой профиль</b>\n"
    "2. Получите код привязки в блоке Telegram\n"
    "3. Отправьте боту: <code>/link &lt;код&gt;</code>"
)

UNKNOWN_COMMAND = "Неизвестная команда. Откройте меню или /help"
EDITED_MESSAGE_IGNORED = "✏️ Правка не учтена. Отправьте исправленный текст новым сообщением."
UNKNOWN_TEXT = "Не понял сообщение.\n\nВыберите раздел в меню внизу или отправьте /start."
ADMIN_ONLY = "Команда доступна только администратору."
VALUE_EMPTY = "Значение не может быть пустым."
MODULE_DISABLED = "Модуль «{name}» отключён в настройках панели."

# --- Buttons ---

BTN_OPEN_MINI_APP = "📱 Открыть Mini App"
BTN_HELP = "❓ Помощь"
BTN_MENU_ADMIN = "✉️ Написать администратору"
BTN_CHAT_STOP = "Завершить"
BTN_PAY = "💳 Оплатить (чек)"
BTN_ALL_CONFIGS = "📁 Все конфиги"
BTN_BACK = "◀️ Назад"
BTN_BACK_SETTINGS = "◀️ Telegram"
BTN_REFRESH = "🔄 Обновить"
BTN_NODES_HEALTH = "🩺 Проверить здоровье"
BTN_NODES_ACTIVATE = "⭐ Сделать активным"
BTN_NODES_BACK = "◀️ К списку узлов"

BTN_SETTINGS_TELEGRAM = "Telegram"
BTN_SETTINGS_TELEGRAM_WEBHOOK = "📱 Telegram / Webhook"
BTN_SETTINGS_NOTIFY = "Уведомления"
BTN_SETTINGS_BACKUPS = "Бэкапы"
BTN_SETTINGS_MONITOR = "Мониторинг"
BTN_SETTINGS_SECURITY = "Безопасность"
BTN_SETTINGS_MAINTENANCE = "Обслуживание"
BTN_TG_WEBHOOK_STATUS = "Статус webhook"
BTN_TG_WEBHOOK_REREGISTER = "♻️ Перерегистрировать"
BTN_TG_WEBHOOK_DELETE = "🗑 Удалить webhook"

# --- Main menu (Reply Keyboard + inline nav) ---

BTN_MENU_STATUS = "📊 Статус"
BTN_MENU_CONFIGS = "📁 Конфиги"
BTN_MENU_MORE = "⋯ Ещё"
BTN_MENU_TRAFFIC = "📈 Трафик"
BTN_MENU_HELP = BTN_HELP
BTN_MENU_HOME = "🏠 Главная"
BTN_MENU_HUB = "🧭 Меню"
BTN_MENU_SETTINGS = "⚙️ Настройки"
BTN_MENU_NODES = "🖥 Узлы"
BTN_MENU_CIDR = "🗂 CIDR"
BTN_MENU_WARPER = "🌐 WARP"
BTN_MENU_AWG2 = "AWG 2.0"
BTN_MENU_UNLOCK_CODES = "🎟 Коды доступа"
BTN_REDEEM_UNLOCK = "🎟 Продлить по ключу"
REDEEM_USER_ONLY = "Продление по ключу доступно только абонентскому аккаунту."
BTN_MENU_PORTAL = "Портал"

BTN_INBOX = "💬 Обращения"
INBOX_TITLE = "Обращения"
INBOX_EMPTY = "Пока нет обращений."
INBOX_REPLY_HINT = "Чтобы ответить абоненту, ответьте на это сообщение."
INBOX_MISSING = "Диалог больше недоступен."
BTN_PREV = "← Назад"
BTN_NEXT = "Далее →"
BTN_REQUESTS = "📥 Заявки"
BTN_MY_REQUEST = "⏳ Статус заявки"
BTN_MY_CONFIGS = "📁 Мои конфиги"
BTN_MY_ACCESS = "🔐 Мой доступ"
BTN_SUPPORT = "💬 Поддержка"
BTN_BIND = "🔗 Привязать аккаунт"
BTN_RENEW_KEY = "🎟 Ввести ключ"
REQUEST_QUEUE_TITLE = "📥 <b>Заявки на рассмотрении</b>"
REQUEST_QUEUE_EMPTY = "Нет заявок на рассмотрении."
REQUEST_GONE = "Заявка уже обработана или срок рассмотрения истёк."
MENU_KEYBOARD_PLACEHOLDER = "Управление панелью"
MENU_KEYBOARD_PLACEHOLDER_USER = "Доступ и подключение"
MENU_KEYBOARD_PLACEHOLDER_GUEST = "Начало работы"
MENU_MORE_TITLE = "📋 <b>Все разделы</b>"

PAY_REQUEST_CREATED = (
    "Пришлите одно фото чека в течение 10 минут. Перед отправкой администратору "
    "бот попросит подтверждение. Закройте на фото лишние личные данные."
)
RECEIPT_ONE = "Принимается одно фото. Если вы уже выбрали чек, подтвердите или отмените его отправку."
RECEIPT_CONFIRM = "Отправить это фото администратору как чек по заявке №{number}?"
RECEIPT_CANCELLED = "Загрузка отменена. Фото не отправлено. Заявка на продление осталась открытой."
RECEIPT_INACTIVE = "Фото не отправлено. Для загрузки чека откройте «Продлить»."
RECEIPT_STALE = "Это подтверждение больше не действует. Проверьте статус продления."
RECEIPT_EXISTS = "Чек уже отправлен на проверку. Повторно отправлять его не нужно."
BTN_RECEIPT_SEND = "Отправить чек"
BTN_RECEIPT_CANCEL = "Отменить загрузку"
BTN_CONNECT = "🔌 Подключить VPN"
BTN_RENEW = "Продлить"
BTN_DEVICES = "Устройства"
BTN_ADD_DEVICE = "Добавить устройство"
REJECT_PROMPT = "Почему вы отклоняете заявку №{number}? Абонент увидит выбранную причину."
REJECT_REASONS = {
    "details": "Недостаточно данных",
    "payment": "Не удалось подтвердить оплату",
    "duplicate": "Повторная заявка",
    "other": "Без указания причины",
}
DECISION_RESULT = "Заявка №{number} · {result}"
DECISION_APPROVE = "одобрена"
DECISION_REJECT = "отклонена"
BTN_BACK_REQUEST = "Вернуться к заявке"

MENU_ACTIONS: dict[str, str] = {
    BTN_CONNECT: "connect",
    BTN_RENEW: "renew",
    BTN_DEVICES: "devices",
    BTN_ADD_DEVICE: "request_more_config",

    BTN_RECEIPT_SEND: "pay_request",
    BTN_INBOX: "inbox",
    BTN_REQUESTS: "requests",
    BTN_MY_REQUEST: "my_request",
    BTN_MY_CONFIGS: "hub_configs",
    BTN_MY_ACCESS: "status",
    BTN_SUPPORT: "support_history",
    BTN_BIND: "link_code",
    BTN_RENEW_KEY: "redeem_unlock",
    BTN_MENU_STATUS: "status",
    admin_text.BTN_SUMMARY: "summary",
    admin_text.BTN_SUBSCRIBERS: "subscribers",
    admin_text.BTN_ALERTS: "node_alerts",
    guest_text.BTN_HOW: "how_to_connect",
    BTN_MENU_CONFIGS: "hub_configs",
    BTN_MENU_MORE: "more",
    BTN_MENU_TRAFFIC: "hub_traffic",
    BTN_MENU_HELP: "help",
    BTN_MENU_ADMIN: "admin_chat",
    BTN_CHAT_STOP: "chat_stop",
    BTN_PAY: "pay_request",
    BTN_MENU_HOME: "home",
    BTN_MENU_HUB: "home",
    BTN_MENU_SETTINGS: "settings",
    BTN_MENU_NODES: "hub_nodes",
    BTN_MENU_CIDR: "cidr",
    BTN_MENU_WARPER: "warper",
    BTN_MENU_AWG2: "awg2",
    "Запросить доступ": "request_access",
    "Запросить ещё конфиг": "request_more_config",
    "Продлить по ключу": "redeem_unlock",
    BTN_REDEEM_UNLOCK: "redeem_unlock",
    BTN_MENU_PORTAL: "portal",
    "У меня есть код привязки": "link_code",
    # Старые подписи кнопок (до обновления меню)
    "🌐 AZ-WARP": "warper",
    "Написать администратору": "admin_chat",
    "Оплатить (чек)": "pay_request",
}

# --- Access requests (Stage 2) ---

BTN_REQUEST_ACCESS = "Запросить доступ"
BTN_REQUEST_MORE_CONFIG = "Запросить ещё конфиг"
BTN_LINK_CODE = "У меня есть код привязки"

BTN_REQUEST_APPROVE = "Одобрить"
BTN_REQUEST_CONFIGURE = "Настроить"
BTN_REQUEST_APPROVE_MORE = "Одобрить (+1)"
BTN_REQUEST_REJECT = "Отклонить"
BTN_REQUEST_EXTEND_30 = "+30 дней"
BTN_REQUEST_EXTEND_60 = "+60 дней"
BTN_REQUEST_EXTEND_CUSTOM = "Свой срок"
BTN_OPEN_REQUEST_PANEL = "Открыть заявку в панели"

REQUESTS_CLOSED = "Приём заявок временно закрыт"
RECEIPT_NOT_PHOTO = "Пришлите чек фотографией (не файлом)"
RECEIPT_ONLY_FOR_EXTEND = (
    "Фото чека принимается только для заявки на продление доступа. "
    "Выберите «Продлить» → «Отправить чек»."
)
REQUEST_ALREADY_DECIDED = "Заявка уже закрыта или срок её рассмотрения истёк."
REQUEST_E1 = "Заявка не может быть принята, напишите администратору"
REQUEST_SUBMITTED = "Заявка отправлена администратору. Ожидайте решения."

# Карточка-виджет статуса заявки (Bot API 10.4). Тексты в HTML шаблона статичны,
# здесь — заголовок и caption, который видят клиенты без поддержки виджетов.
WIDGET_ACCESS_TITLE = "🔐 Заявка на доступ к VPN"
WIDGET_ACCESS_PENDING = "⏳ Заявка ожидает решения администратора"
WIDGET_ACCESS_APPROVED = "✅ Доступ выдан"
WIDGET_ACCESS_REJECTED = "❌ Заявка отклонена"
WIDGET_ACCESS_UNKNOWN = "❔ Заявка не найдена"

# Hub-виджет: главное меню, статус, трафик и заявки в одном сообщении.
WIDGET_HUB_CAPTION = "🧭 Меню панели — нажмите кнопку в сообщении"
REQUEST_MORE_SUBMITTED = "Запрос на дополнительное устройство отправлен администратору."
REQUEST_RECEIPT_OK = "Чек принят. Администратор проверит оплату."
REQUEST_LINK_HINT = "Привязка: отправьте боту <code>/link &lt;код&gt;</code>. Код — в панели: «Мой профиль» → Telegram."
CHAT_ENTER = (
    "Напишите сообщение — оно уйдёт администратору. "
    "Чтобы выйти из переписки, нажмите «Завершить»."
)
CHAT_SENT = "Отправлено администратору."
CHAT_STOPPED = "Диалог завершён. Если понадобится помощь, напишите снова."
CHAT_TEXT_ONLY = "В переписке только текст: фото чека отправьте через «Продлить» → «Отправить чек»."
CHAT_TOO_LONG = "Сообщение длиннее 4096 символов — сократите текст."
CHAT_DISABLED = "Чат с администратором отключён в настройках панели."
CHAT_NEED_LINK = "Сначала привяжите аккаунт: отправьте <code>/link &lt;код&gt;</code>."
ADMIN_NO_RIGHTS = "Это действие доступно только администраторам."
ADMIN_REQUEST_APPROVED = "✅ Одобрено · {admin}"
ADMIN_REQUEST_REJECTED = "❌ Отклонено · {admin}"
REQUEST_OPEN_IN_PANEL = "Параметры заявки настройте в веб-панели: <code>/users?request={request_id}</code>"
REQUEST_NEED_PRESET = (
    "Шаблон по умолчанию не задан — одобрить в один клик нельзя. "
    "Откройте заявку в панели и выберите узлы и протоколы."
)
REQUEST_EXTEND_CUSTOM_TEXT = "Задайте срок доступа в веб-панели по заявке."

BOT_COMMANDS_PUBLIC: tuple[tuple[str, str], ...] = (
    ("start", "Главное меню"),
    ("link", "Привязать аккаунт"),
    ("help", "Справка по командам"),
)

BOT_COMMANDS_USER: tuple[tuple[str, str], ...] = (
    ("start", "Главное меню"),
    ("status", "Мой доступ и лимиты"),
    ("myconfigs", "Мои VPN-конфиги"),
    ("config", "Найти конфиг по имени"),
    ("traffic", "Мой трафик"),
    ("portal", "Открыть клиентский портал"),
    ("admin", "Написать администратору"),
    ("help", "Справка по командам"),
)

BOT_COMMANDS_ADMIN: tuple[tuple[str, str], ...] = (
    ("start", "Главное меню"),
    ("status", "Статус панели и узла"),
    ("requests", "Заявки на доступ"),
    ("inbox", "Обращения абонентов"),
    ("configs", "Все VPN-конфиги"),
    ("config", "Найти конфиг по имени"),
    ("traffic", "Трафик по всем конфигам"),
    ("nodes", "VPN-узлы"),
    ("cidr", "Состояние списков CIDR"),
    ("warper", "Статус AZ-WARP"),
    ("awg2", "Статус AWG 2.0"),
    ("unlock", "Создать ключ продления"),
    ("portal", "Открыть клиентский портал"),
    ("settings", "Настройки панели"),
    ("help", "Справка по командам"),
)

# --- /start ---

START_LINKED = "<b>{username} · Мой VPN</b>\nДоступ · {access}"
ROLE_LABELS = {
    "admin": "Администратор",
    "user": "Пользователь",
}

# --- /help ---

HELP_TITLE = "<b>Команды бота</b>"
HELP_ARGUMENTS = {"link": " &lt;код&gt;", "config": " &lt;имя&gt;"}
HELP_LINK_HINT = "Код привязки можно получить в разделе «Мой профиль» веб-панели."
HELP_INLINE_HINT = "Для быстрого поиска введите @имя_бота и название конфига."
HELP_FOOTER = "<i>Главное меню также открывается кнопками внизу чата.</i>"

# --- /status ---

STATUS_TITLE = "📊 <b>Статус панели</b>"
STATUS_BODY = (
    "{title}\n\n"
    "🖥 Узел: <b>{node_name}</b>\n"
    "📁 Конфигов на узле: <b>{total_configs}</b>\n"
    "🔐 OpenVPN online: <b>{connected_openvpn}</b>\n"
    "🛡️ WireGuard online: <b>{connected_wireguard}</b>\n"
    "🌐 IP сервера: <code>{server_ip}</code>"
)
STATUS_SERVER_HEADER = "\n🖥 <b>Ресурсы сервера</b>"
STATUS_SERVER_METRICS = (
    "CPU <b>{cpu}%</b> · RAM <b>{ram}%</b> ({mem_used} / {mem_total})\n"
    "Диск <b>{disk}%</b> · аптайм {uptime}"
)
STATUS_SERVER_LOAD = "Load avg: <code>{load_1m}</code> / <code>{load_5m}</code> / <code>{load_15m}</code>"
STATUS_SERVER_NETWORK = "\n🌐 <b>Сеть</b> (сейчас)\n{iface_lines}"
STATUS_SERVER_NETWORK_LINE = "{state} <code>{name}</code> ↑ {tx_mbps} · ↓ {rx_mbps} Mbps"
STATUS_SERVER_NETWORK_EMPTY = "\n🌐 <b>Сеть</b>: интерфейсы не найдены"
STATUS_SERVER_UNAVAILABLE = "\n🖥 <i>Мониторинг сервера ({node_name}) временно недоступен</i>"
STATUS_FOOTER = "\n\n🕐 <i>Обновлено: {timestamp}</i>"
STATUS_UNAVAILABLE = "⚠️ Не удалось получить статус: узел недоступен. Попробуйте позже."
STATUS_USER_TITLE = "🔐 <b>Мой доступ</b>"
STATUS_USER_BODY = "{title}\nКонфигов: <b>{configs}</b>\nДоступ: <b>{access}</b>"
STATUS_USER_REASON = "\nПричина: {reason}"
STATUS_USER_TRAFFIC = "\nТрафик: <b>{used}</b> из <b>{limit}</b>"

# --- /configs ---

CONFIGS_LIST = (
    "📁 <b>Конфигурации</b> · {filter_label}\n"
    "Стр. {page}/{total_pages} · конфигов: <b>{count}</b>{hint}\n\n"
    "{preview}\n"
    "<i>Выберите клиента ↓</i>"
)
CONFIGS_FILTER_ALL = "все типы"
CONFIGS_FILTER_OVPN = "🔐 OpenVPN"
CONFIGS_FILTER_WG_AWG = "🛡️ WG/AWG 1.5"
CONFIGS_FILTER_AWG2 = "🌀 AWG 2.0"
CONFIGS_FILTER_HINT = "\n💡 🔐 OpenVPN · 🛡️ WG/AWG 1.5 · 🌀 AWG 2.0 — метка на каждой кнопке"
CONFIGS_FILTER_HINT_WG_AWG = (
    "\n💡 <b>WG/AWG 1.5</b> — WireGuard и AmneziaWG · <b>AWG 2.0</b> — AmneziaWG 2.0"
    "\nПри выборе фильтра сразу откроются файлы нужного типа"
)
CONFIGS_NONE = "📭 Конфигурации не найдены.\n\nСоздайте клиента в веб-панели или Mini App."
CONFIGS_NONE_USER = (
    "📭 У вас пока нет конфигураций.\n\n"
    "Напишите администратору — он выдаст доступ."
)
CONFIGS_NODE_NO_FILES_USER = (
    "⚠️ Файлы профилей сейчас недоступны.\n\n"
    "Напишите администратору — он проверит сервер."
)

CONFIGS_FILTER_EMPTY = "<i>Нет клиентов с файлами этого типа.</i>"
CONFIGS_NODE_NO_FILES = (
    "⚠️ На узле <b>{node}</b> нет файлов профилей — скачивать нечего.\n\n"
    "Сделайте узел активным (<b>Узлы</b> → «Сделать активным») и нажмите "
    "<b>Настройки → Обслуживание VPN → Пересоздать профили</b>."
)

# --- /traffic ---

TRAFFIC_FLEET_TITLE = "📊 <b>Трафик · сводка</b>"
TRAFFIC_USER_TITLE = "📊 <b>Мой трафик</b>"
TRAFFIC_USER_SCOPE = "<i>Только ваши конфиги</i>\n"
TRAFFIC_SUMMARY = (
    "{title}\n\n"
    "🖥 Узел: <b>{node_name}</b>\n"
    "{scope_hint}"
    "Конфигов: <b>{count}</b> · онлайн <b>{active}</b>\n"
    "За 24 ч: <b>{traffic_1d}</b> · всего: <b>{total_all}</b>\n\n"
    "🏆 <b>Топ-5 за сутки</b>\n"
    "{top_lines}"
)
TRAFFIC_TOP_LINE = "{medal} {status} <code>{name}</code> — {traffic}"
TRAFFIC_TOP_EMPTY = "<i>За последние 24 ч трафика нет</i>"
TRAFFIC_NONE = "📭 У вас нет конфигураций для отображения трафика."
TRAFFIC_NO_STATS = "📊 Статистика трафика ещё не собрана."

CONFIG_NOT_FOUND = "Конфиг <code>{name}</code> не найден."
CONFIG_NOT_FOUND_ID = "Конфигурация не найдена."
CONFIG_SEND_OK_ONE = "✅ Файл конфига <b>{name}</b> отправлен в чат"
CONFIG_SEND_FAILED = "❌ Не удалось отправить конфиг: {detail}"
CONFIG_SEND_PARTIAL = "⚠️ Отправлено {sent} из {total}, не ушло: {files}"
CONFIG_SEND_UNKNOWN = "неизвестная ошибка"
CONFIG_PICK_PROTOCOL = (
    "📄 <b>{name}</b>\n"
    "Тип: <code>{vpn_type}</code>\n"
    "🌍 Узел: <b>{node}</b>\n\n"
    "Выберите протокол:"
)
CONFIG_CHOOSE_NODE = (
    "📄 <b>{name}</b>\n"
    "Это имя есть на нескольких узлах.\n\n"
    "Выберите конфигурацию:"
)
CONFIG_NODE_UNAVAILABLE = "⚠️ Узел конфигурации недоступен. Проверьте связь с сервером."
CONFIG_NODE_UNAVAILABLE_USER = "⚠️ Сервер сейчас не отвечает. Попробуйте через несколько минут."
CONFIGS_NODES_SKIPPED = "\n\n⚠️ Не отвечают: <b>{nodes}</b>. Конфиги этих серверов в списке не показаны."
CONFIG_PICK_FILE = (
    "📄 <b>{name}</b>\n"
    "🌍 Узел: <b>{node}</b>\n"
    "{protocol}\n\n"
    "{preview}\n\n"
    "<i>Выберите файл ↓</i>"
)
CONFIG_GROUP_NOT_FOUND = "Группа конфигов не найдена."
CONFIG_FILE_NOT_FOUND = "Файл конфигурации не найден."
BTN_CONFIG_BACK = "◀️ К протоколам"
BTN_CONFIG_PICK_ANOTHER = "📤 Ещё файл"

# --- Inline mode ---

INLINE_MINI_APP_TITLE = "📱 AdminPanelAZ Mini App"
INLINE_MINI_APP_DESC = "Открыть панель в Telegram"
INLINE_MINI_APP_MESSAGE = (
    "📱 <b>AdminPanelAZ Mini App</b>\n\n"
    "Откройте панель для управления конфигами:\n"
    "<code>{mini_app_url}</code>"
)
INLINE_UNLINKED_TITLE = "🔗 Привязка аккаунта"
INLINE_UNLINKED_DESC = "Telegram не привязан к панели"
INLINE_CONFIG_TITLE = "📄 {name} ({vpn_type})"
INLINE_CONFIG_ARTICLE_DESC = "Конфиг {vpn_type} · узел {node}"
INLINE_CONFIG_MESSAGE = (
    "📄 <b>{name}</b>\n"
    "Тип: <code>{vpn_type}</code>\n\n"
    "Mini App: <code>{mini_app_url}</code>"
)
INLINE_EMPTY_TITLE = "🔍 Ничего не найдено"
INLINE_EMPTY_DESC = "Запрос: {query}"
INLINE_EMPTY_MESSAGE = "Конфиги по запросу <code>{query}</code> не найдены."
INLINE_PRIVATE_ONLY_TITLE = "🔒 Только в личном чате"
INLINE_PRIVATE_ONLY_DESC = "Конфиги недоступны в группах и чужих чатах"
INLINE_PRIVATE_ONLY_MESSAGE = (
    "Конфиги доступны только в личном чате с ботом. Откройте диалог с ботом и повторите запрос."
)
INLINE_PRIVATE_ONLY_BUTTON = "Открыть личный чат"

# --- /settings root ---

SETTINGS_ROOT_BODY = (
    "⚙️ <b>Настройки</b>\n\n"
    "Интерактив: {interactive}\n"
    "Токен: {token_state}\n"
    "Webhook: {webhook_state}\n"
    "Secret: {secret_state}\n\n"
    "Выберите раздел:"
)

# --- /settings → Telegram ---

TG_SETTINGS_TITLE = "📱 <b>Telegram — настройки</b>"
TG_SETTINGS_BODY = (
    "{title}\n\n"
    "Токен: {token_icon} {token_state}\n"
    "Username: <code>{username}</code>\n"
    "Max auth age: <code>{max_age}</code> сек\n"
    "Chat ID: <code>{chat_id}</code>\n"
    "Уведомления: <b>{notify}</b>\n"
    "TG при бэкапе: <b>{notify_backup}</b>\n"
    "Интерактив: <b>{interactive}</b>\n"
    "Webhook: {webhook_icon} {webhook_state}\n"
    "Mini App: <code>{mini_app_url}</code>"
)
TG_USERNAME_DEFAULT = "(не задан)"
TG_CHAT_DEFAULT = "(не задан)"
TG_ASK_USERNAME = "Введите username бота (без @ или с @):"
TG_ASK_CHAT = "Введите Chat ID для уведомлений:"
TG_ASK_AGE = "Введите max auth age (30–86400 сек):"
TG_ASK_TOKEN = "Введите новый токен бота:"
BTN_TG_NOTIFY = "🔔 Уведомления: {state}"
BTN_TG_BACKUP = "📦 TG при бэкапе: {state}"
BTN_TG_INTERACTIVE = "🤖 Интерактив: {state}"
BTN_TG_USERNAME = "✏️ Username"
BTN_TG_CHAT = "✏️ Chat ID"
BTN_TG_AGE = "✏️ Max auth age"
BTN_TG_TOKEN = "🔑 Сменить токен"
BTN_TG_TEST_CHAT = "📤 Тест chat_id"
BTN_BACK_TO_SETTINGS = "◀️ Настройки"
TG_NO_PENDING_TOKEN = "Нет ожидающего токена. Начните заново."
TG_NO_PENDING_TOKEN_SHORT = "Нет ожидающего токена."
TG_AGE_INVALID = "Введите целое число от 30 до 86400."
TG_AGE_RANGE = "Допустимый диапазон: 30–86400 сек."
TG_WEBHOOK_HEALTH_TITLE = "🩺 <b>Webhook Telegram</b>"
TG_WEBHOOK_FETCH_FAILED = (
    "❌ <b>Не удалось получить статус webhook</b>\n\n"
    "{detail}\n\n"
    "Проверьте токен бота, исходящий доступ сервера к Telegram API и повторите обновление."
)
TG_WEBHOOK_REGISTERED = "зарегистрирован"
TG_WEBHOOK_NOT_REGISTERED = "не зарегистрирован"
TG_WEBHOOK_NONE = "—"
TG_WEBHOOK_CUSTOM_CERT_YES = "свой"
TG_WEBHOOK_CUSTOM_CERT_NO = "стандартный"
TG_WEBHOOK_LINE_STATUS = "Статус: <b>{value}</b>"
TG_WEBHOOK_LINE_URL = "URL: <code>{value}</code>"
TG_WEBHOOK_LINE_PENDING = "В очереди Telegram: <code>{value}</code>"
TG_WEBHOOK_LINE_IP = "IP Telegram: <code>{value}</code>"
TG_WEBHOOK_LINE_LAST_ERROR = "Последняя ошибка: <code>{value}</code>"
TG_WEBHOOK_LINE_LAST_ERROR_DATE = "Время ошибки: <code>{value}</code>"
TG_WEBHOOK_LINE_SYNC_ERROR_DATE = "Сбой синхронизации: <code>{value}</code>"
TG_WEBHOOK_LINE_MAX_CONNECTIONS = "Макс. подключений: <code>{value}</code>"
TG_WEBHOOK_LINE_ALLOWED_UPDATES = "Типы обновлений: <code>{value}</code>"
TG_WEBHOOK_LINE_CUSTOM_CERT = "Сертификат: <code>{value}</code>"
# Unparseable webhook URL: never echo the raw value, its path segment is the webhook secret.
TG_WEBHOOK_URL_UNREADABLE = "⚠️ URL не разобран, скрыт"


# --- /settings → Maintenance ---

BTN_MNT_REBOOT_EXECUTE = "🚨 Перезагрузить"
MNT_REBOOT_LIST = "🔁 <b>Перезагрузка сервера ОС</b>\n\nВыберите узел:"
MNT_REBOOT_CONFIRM = "⚠️ Точно перезагрузить <b>{node_name}</b>?\nПерезагрузка ОС сервера."
MNT_REBOOT_FINAL_CONFIRM = (
    "⚠️ <b>Последнее подтверждение</b>\n\n"
    "Перезагрузить <b>{node_name}</b>?\n"
    "Будет выполнена перезагрузка ОС сервера."
)

# --- /settings → Backups ---

BK_TITLE = "💾 <b>Бэкапы</b>\n"
BK_LIST_TITLE = "📋 <b>Архивы</b> (стр. {page}/{total_pages})\n"
BK_LIST_EMPTY = "Архивов нет."
BK_AUTO_LINE = "Авто-бэкап: <b>{state}</b> (каждые <code>{days}</code> дн.)"
BK_TG_LINE = "TG при бэкапе: <b>{state}</b>"
BK_AZ_LINE = "AZ-бэкап: <b>{state}</b>"
BK_AWG2_LINE = "Слой AWG 2.0: <b>{state}</b>"
BK_RETENTION_LINE = "Хранить копий: <code>{count}</code>"
BK_ARCHIVE_COUNT_LINE = "Архивов на сервере: <b>{count}</b>"
BK_LAST_TITLE = "Последние:"
BK_ENTRY_LINE = "• <code>{file_name}</code> ({size})"
BK_ENTRY_INDEXED_LINE = "{index}. <code>{file_name}</code>\n   {size} · {created_at}"
CONFIRM_BUTTON_EXPIRED = (
    "⌛ Кнопка уже использована или устарела, ничего не выполнено. Откройте раздел заново: /settings"
)
BK_NOT_FOUND = "❌ Архив не найден."
BK_CREATE_PROMPT = "Создать бэкап сейчас?\nСостав: панель, конфиги VPN и включённые AZ/AWG 2.0."
BK_DELETE_PROMPT = "⚠️ Удалить архив?\n<code>{file_name}</code>"
BK_RESTORE_PROMPT = "⚠️ <b>Восстановить из бэкапа?</b>\n<code>{file_name}</code>\n\n{restore_warn}"
BK_TEST_QUEUED = "Задача поставлена в очередь"
BTN_BK_AUTO = "⏰ Авто: {state}"
BTN_BK_TG = "📦 TG при бэкапе: {state}"
BTN_BK_AZ = "🛡 AZ: {state}"
BTN_BK_AWG2 = "🧩 AWG 2.0: {state}"
BTN_BK_CREATE = "➕ Создать"
BTN_BK_TEST_TG = "📤 Тест TG"
BTN_BK_LIST = "📋 Список"
BTN_BK_BACK = "◀️ Бэкапы"
BTN_BK_DELETE = "🗑"
BTN_BK_RESTORE = "♻️ {name}"

# --- /settings → Monitoring ---

MON_TITLE = "📊 <b>Мониторинг CPU/RAM</b>\n\n"
MON_CPU_LINE = "Порог CPU: <code>{value}%</code>"
MON_RAM_LINE = "Порог RAM: <code>{value}%</code>"
MON_INTERVAL_LINE = "Интервал: <code>{value}</code> сек"
MON_COOLDOWN_LINE = "Cooldown: <code>{value}</code> мин"
MON_SUSTAINED_LINE = "Длительность: <code>{value}</code> сек"
MON_ENV_NOTE = "<i>Значения сохраняются в .env; для полного применения может потребоваться перезапуск.</i>"
BTN_MON_CPU = "✏️ CPU %"
BTN_MON_RAM = "✏️ RAM %"
BTN_MON_INTERVAL = "✏️ Интервал"
BTN_MON_COOLDOWN = "✏️ Cooldown"
BTN_MON_SUSTAINED = "✏️ Длительность"

# --- /settings → Security ---

SEC_TITLE = "🛡 <b>Безопасность</b>\n"
SEC_IP_RESTRICTION_LINE = "IP-ограничение: <b>{state}</b>"
SEC_WHITELIST_LINE = "iptables whitelist: {icon} {state}"
SEC_WHITELIST_ON = "активен"
SEC_WHITELIST_OFF = "нет"
SEC_BLOCK_SCANNERS_LINE = "Блок сканеров: <b>{state}</b>"
SEC_ALLOWED_COUNT_LINE = "Постоянных IP: <code>{count}</code>"
SEC_ALLOWED_LINE = "Разрешённые: {value}"
SEC_TEMP_COUNT_LINE = "Временных IP: <code>{count}</code>"
SEC_BANS_COUNT_LINE = "Банов сканеров: <code>{count}</code>"
SEC_TEMP_LIST_TITLE = "Временный whitelist:"
SEC_TEMP_ENTRY_LINE = "• <code>{ip}</code> ({hours} ч.)"
SEC_TEMP_LIST_EMPTY = "Временный whitelist пуст."
SEC_BANS_TITLE = "🚷 <b>Баны сканеров</b>\n"
SEC_BANS_EMPTY = "Активных банов сканеров нет."
SEC_TEMP_LIST_HEADER = "⏱ <b>Временный whitelist</b>\n"
SEC_TEMP_ROW = "{index}. <code>{ip}</code> — {hours} ч."
SEC_BAN_ROW = "{index}. <code>{ip}</code>"
SEC_RECORD_NOT_FOUND = "❌ Запись не найдена."
SEC_BAN_NOT_FOUND = "❌ Бан не найден."
SEC_TMP_NEED_IP = "Сначала введите IP."
SEC_TMP_ADDED = "✅ IP {ip} добавлен на {hours} ч."
SEC_TEMP_REMOVED = "✅ IP {ip} удалён из temp whitelist."
SEC_UNBANNED = "✅ IP {ip} разблокирован."
SEC_ASK_ALLOW = "Введите IP или CIDR для постоянного whitelist\n(например <code>192.168.1.0/24</code>):"
SEC_ASK_TMP = "Введите IP для временного whitelist\n(например <code>1.2.3.4</code>):"
SEC_BAD_IP = "Некорректный IP или CIDR."
SEC_ALREADY_ALLOWED = "IP {ip} уже в whitelist."
SEC_ALLOWED_ADDED = "✅ IP {ip} добавлен в whitelist."
SEC_TMP_CHOOSE_HOURS = "IP <code>{ip}</code> — выберите срок:"
BTN_SEC_IP = "🔒 IP-ограничение: {state}"
BTN_SEC_SCAN = "🚫 Блок сканеров: {state}"
BTN_SEC_ALLOW = "➕ IP в whitelist"
BTN_SEC_TMP = "⏱ Temp IP"
BTN_SEC_TMP_LIST = "📋 Temp список"
BTN_SEC_BANS = "🚷 Баны"

# --- Settings shared ---

SETTINGS_UNKNOWN_PARAM = "❌ Неизвестный параметр."
SETTINGS_ASK_INT = "Введите {label} ({lo}–{hi}):"
SETTINGS_INT_RANGE = "Введите целое число от {lo} до {hi} ({label})."
SETTINGS_VALUE_SAVED = "✅ {label}: {value}"

# --- Redeem by unlock code ---

RENEW_PROMPT = (
    "Пришлите ключ продления одним сообщением. Ключ выдаёт администратор; передумали — /start."
)
RENEW_NO_ACCOUNT = "Аккаунт не найден. Нажмите «Запросить доступ» или напишите администратору."
RENEW_ACCEPTED = "✅ Ключ принят. Доступ продлён на {days} дн. Срок и конфиги — в Mini App: бот → «Конфиги»."

UNLOCK_CODES_DISABLED = "Раздел кодов доступа отключён."

# --- /unlock (create unlock code) ---

UNLOCK_ROOT_TEXT = (
    "🎟 <b>Создание ключа продления</b>\n\n"
    "Введите срок продления в днях, затем выберите протоколы и режим кода.\n"
    "Можно быстро выбрать один из пресетов ниже."
)
UNLOCK_MODE_TEXT = (
    "🎟 <b>Создание ключа продления</b>\n\n"
    "Срок продления: <b>{days}</b> дн.\n"
    "Протоколы: <b>{protocols}</b>\n\n"
    "Выберите режим кода:"
)
UNLOCK_CREATED_TEXT = (
    "✅ <b>Ключ продления создан</b>\n\n"
    "Код: <code>{code}</code>\n"
    "Срок продления: <b>{days}</b> дн.\n"
    "Режим: <b>{mode}</b>\n"
    "Активаций: <b>{count}</b>\n"
    "Протоколы: <b>{protocols}</b>"
)
UNLOCK_CANCELLED = "Создание ключа продления отменено."
UNLOCK_BAD_PRESET = "Неизвестный пресет ключа продления."
UNLOCK_BAD_ACTION = "Неизвестное действие ключа продления."
UNLOCK_NEED_DRAFT = "Сначала задайте срок и протоколы ключа продления."
UNLOCK_DAYS_INVALID = "Введите срок продления в днях."
UNLOCK_DAYS_RANGE = "Срок продления должен быть от 1 до 3650 дней."
UNLOCK_PROTOCOLS_EMPTY = "Введите протоколы для ключа продления."
UNLOCK_PROTOCOLS_UNKNOWN = "Неизвестный протокол. Используйте OpenVPN, WG/AWG 1.5, AWG 2.0 или «все»."
UNLOCK_PROTOCOLS_NEED_ONE = "Введите хотя бы один протокол."
UNLOCK_MODE_INVALID = "Выберите режим Single или Multi."
UNLOCK_ASK_PROTOCOLS = (
    "Введите протоколы через запятую или пробел.\n"
    "Доступны: OpenVPN, WG/AWG 1.5, AWG 2.0.\n"
    "Можно написать «все»."
)
BTN_UNLOCK_SINGLE = "Single"
BTN_UNLOCK_MULTI = "Multi"
BTN_UNLOCK_CANCEL = "Отмена"
BTN_UNLOCK_PRESET_OVPN30 = "30д OpenVPN"
BTN_UNLOCK_PRESET_ALL30 = "30д все"
BTN_UNLOCK_BACK = "◀️ Назад"

BK_PRESET_DAYS_BUTTON = "{days} дн."
BK_PRESET_RETENTION_BUTTON = "{count} коп."
BK_CUSTOM_DAYS_BUTTON = "✏️ Свой интервал"
BK_CUSTOM_RETENTION_BUTTON = "✏️ Своё хранение"
BK_RESTORE_NODE = "🖥 Списки AntiZapret и слой AWG 2.0 вернутся на узел <b>{node}</b>.\n\n"
BK_RESTORE_NODE_UNKNOWN = (
    "🖥 Списки AntiZapret и слой AWG 2.0 сняты с узла: <b>{node}</b>. В панели его не нашлось, поэтому "
    "восстановятся только данные панели. Чтобы выбрать другой узел, откройте «Бэкапы» в веб-панели.\n\n"
)
BK_RESTORE_WARN = (
    "Текущие данные будут перезаписаны. "
    "После восстановления панель будет автоматически перезапущена."
)


# --- /cidr ---

CIDR_TITLE = "🗂 <b>CIDR pipeline</b>"
CIDR_BODY = (
    "{title}\n\n"
    "Всего CIDR: <code>{total}</code>\n"
    "Последний refresh: <code>{last_status}</code>\n"
    "Завершён: <code>{last_finished}</code>\n"
    "Активная задача: <code>{active_task}</code>\n"
    "Последняя компиляция: <code>{last_compile}</code>\n"
    "Последний deploy: <code>{last_deploy}</code>"
)
CIDR_NONE = "—"
CIDR_ERROR = "Не удалось получить статус CIDR: {detail}"

# --- /warper ---

WARPER_TITLE = "🌐 <b>AZ-WARP</b>"
WARPER_BODY = (
    "{title}\n\n"
    "Узел: <code>{node_name}</code> ({node_host})\n"
    "Статус: <code>{status}</code>"
)
WARPER_DISABLED = MODULE_DISABLED.format(name="AZ-WARP")
WARPER_ERROR = "Не удалось получить статус AZ-WARP: {detail}"

# --- /awg2 ---

AWG2_TITLE = "🛡️ <b>AWG 2.0</b>"
AWG2_YES = "да"
AWG2_NO = "нет"
AWG2_NONE = "—"
AWG2_MISSING = "Не хватает: <code>{components}</code>"
AWG2_INSTALL_HINT = "Установка на узле (SSH, не из бота):\n<code>{command}</code>"
AWG2_HEALTH_ERROR = "Ошибка health: <code>{detail}</code>"
AWG2_BODY = (
    "{title}\n\n"
    "Узел: <code>{node_name}</code> ({node_host})\n"
    "Установлен: <b>{installed_label}</b>\n"
    "{details}"
    "Online: <b>{online_count}</b> · peers: <b>{peer_count}</b>\n"
    "Интерфейсы: <code>{ifaces_summary}</code>\n"
    "Топ трафика:\n{top_traffic}"
)
AWG2_DISABLED = MODULE_DISABLED.format(name="AWG 2.0")
AWG2_ERROR = "Не удалось получить статус AWG 2.0: {detail}"

# --- /nodes ---

NODES_NONE = "—"
NODES_LIST_TITLE = "🖥 <b>VPN-узлы</b>"
NODES_LIST = "{title}\n\nСтр. {page}/{total_pages}, всего: <b>{count}</b>\n★ — активный узел"
NODES_EMPTY = "VPN-узлы не найдены. Добавьте узел в веб-панели."
NODES_NOT_FOUND = "Узел не найден."
NODES_ACTIVE_MARK = " ★"
NODES_LOCAL_MARK = " (локальный)"
NODES_TRANSPORT_LOCAL = "локальный"
NODES_TRANSPORT_MTLS = "mTLS"
NODES_TRANSPORT_HTTP = "HTTP"
NODES_CARD_TITLE = "🖥 <b>Узел</b>"
NODES_CARD = (
    "{title}\n\n"
    "<b>{name}</b>{active_mark}{local_mark}\n"
    "Адрес: <code>{host}:{port}</code>\n"
    "Статус: {status_icon} <code>{status}</code>\n"
    "Транспорт: <code>{transport}</code>\n"
    "Последний контакт: <code>{last_seen}</code>"
)
NODES_LINE_SERVER_IP = "IP сервера: <code>{value}</code>"
NODES_LINE_SERVICES = "Службы: <code>{active}/{total}</code>"
NODES_LINE_AGENT = "Node agent: <code>{value}</code>"
NODES_LINE_AZ = "AntiZapret: <code>{value}</code>"
NODES_LINE_ERROR = "Ошибка: <code>{value}</code>"
NODES_STATUS_LABELS = {
    "online": "онлайн",
    "offline": "недоступен",
    "unknown": "неизвестно",
}

# --- Admin settings screens ---

BTN_YES = "✅ Да"
BTN_CANCEL = "❌ Отмена"

MNT_TITLE = "🔧 <b>Обслуживание</b>"
MNT_ANTIZAPRET_PATH_LINE = "Путь AntiZapret:\n<code>{path}</code>"
MNT_DANGER_NOTE = "Опасные операции требуют подтверждения."
MNT_BTN_DOALL = "▶️ doall.sh"
MNT_BTN_RECREATE = "♻️ Пересоздать профили"
MNT_BTN_REBOOT = "🔁 Перезагрузка сервера"
MNT_BTN_SERVICE = "🔄 Перезапуск службы"
MNT_BTN_REBOOT_CANCEL = "❌ Отменить"
MNT_BTN_START = "✅ Запустить"
MNT_BTN_RECREATE_CONFIRM = "✅ Пересоздать"
MNT_BTN_RESTART = "✅ Перезапустить"
MNT_SVC_TITLE = "🔄 <b>Перезапуск службы VPN</b>\n\nВыберите службу:"
MNT_NODE_LINE = "🖥 Узел: <b>{node_name}</b>\n\n"
MNT_NODE_CHANGED = "❌ Активный узел сменился: был {asked}, сейчас {current}. Ничего не запущено, откройте раздел заново."
MNT_DOALL_CONFIRM = "⚠️ Запустить <b>doall.sh</b>?\nОперация может занять несколько минут."
MNT_RECREATE_CONFIRM = "⚠️ Пересоздать профили клиентов?\nМожет затронуть активные подключения."
MNT_SVC_CONFIRM = (
    "⚠️ <b>Перезапустить службу?</b>\n"
    "<code>{service}</code>\n\n"
    "Активные VPN-сессии будут прерваны."
)
MNT_NO_NODES = "❌ Нет доступных узлов."
MNT_NODE_NOT_FOUND = "❌ Узел не найден."
MNT_BAD_NODE = "❌ Некорректный узел."
MNT_BAD_ID = "❌ Некорректный идентификатор."
MNT_UNKNOWN_SERVICE = "❌ Неизвестная служба."
MNT_REBOOT_SCHEDULED = (
    "✅ Перезагрузка <b>{node_name}</b> через {delay_seconds} с.{warning}\n"
    "Выполнение: <code>{execute_at}</code>"
)
MNT_REBOOT_CANCELLED = "✅ Перезагрузка <b>{node_name}</b> отменена."
MNT_DOALL_BUSY_FALLBACK = "doall уже выполняется"
MNT_DOALL_QUEUED_FALLBACK = "doall поставлен в очередь"

AN_TITLE = "🔔 <b>Уведомления администратору</b>\n\n"
AN_TG_ID_LINE = "Telegram ID: <code>{value}</code>"
AN_TG_ID_NONE = "(не задан)"
AN_GLOBAL_LINE = "Глоб. TG-уведомления: <b>{state}</b>"
AN_TOKEN_LINE = "Токен бота: {icon} {state}"
AN_TOKEN_SET = "задан"
AN_TOKEN_UNSET = "не задан"
AN_ENABLED_COUNT = "Включено событий: <b>{enabled}/{total}</b>"
AN_GROUPS_PROMPT = "Группы — выберите группу:"
AN_GROUP_HINT = "{icon} <b>{title}</b> — Включено {enabled}/{total}, нажмите для переключения:"
AN_BTN_TG_ID = "✏️ Telegram ID"
AN_BTN_MY_ID = "📱 Мой ID"
AN_BTN_TEST = "📤 Тест"
AN_BTN_GROUP_ON = "✅ Всё в группе ВКЛ"
AN_BTN_GROUP_OFF = "❌ Всё в группе ВЫКЛ"
AN_BTN_GROUPS = "◀️ Группы"
AN_BTN_ALL_ON = "✅ Все ВКЛ"
AN_BTN_ALL_OFF = "❌ Все ВЫКЛ"
AN_UNKNOWN_GROUP = "❌ Неизвестная группа."
AN_UNKNOWN_EVENT = "❌ Неизвестное событие."
AN_UNKNOWN_COMMAND = "❌ Неизвестная команда."
AN_ASK_TG_ID = "Введите Telegram ID для уведомлений (или отправьте «-» для очистки):"
AN_BAD_TG_ID = "Telegram ID должен быть числом или «-» для очистки."
AN_TG_ID_SAVED = "✅ Telegram ID сохранён: {tg_id}"
AN_TG_ID_SET = "✅ Telegram ID: {tg_id}"
AN_TG_ID_CLEARED = "✅ Telegram ID очищен."

BK_BTN_CREATE_CONFIRM = "✅ Создать"
BK_BTN_DELETE_CONFIRM = "✅ Удалить"
BK_BTN_RESTORE_CONFIRM = "✅ Восстановить"
BK_CREATED = "✅ Бэкап создан: {file_name}"
BK_INCOMPLETE = "⚠️ Не всё вошло в бэкап: {warnings}"
BK_DELETED = "✅ Удалён: {file_name}"
BK_RESTORED = "✅ Восстановлено: {file_name}\n{restart_message}"
BK_RESTORED_WARNINGS = (
    "⚠️ Восстановлено: {file_name}\n{restart_message}\n\n"
    "Данные панели восстановлены, но не всё применено:\n{warnings}"
)
BK_FIELD_DAYS = "интервал авто-бэкапа, дней"
BK_FIELD_RETENTION = "число хранимых копий"
BK_DEFAULT_FIELD = "значение"

MON_FIELD_CPU = "CPU порог, %"
MON_FIELD_RAM = "RAM порог, %"
MON_FIELD_INTERVAL = "Интервал проверки, сек"
MON_FIELD_COOLDOWN = "Cooldown, мин"
MON_FIELD_SUSTAINED = "Мин. длительность нагрузки, сек"
MON_DEFAULT_FIELD = "значение"

SEC_EMPTY_VALUE = "(пусто)"
SEC_BTN_HOUR_1 = "1 ч."
SEC_BTN_HOUR_12 = "12 ч."
SEC_BTN_HOUR_24 = "24 ч."

SETTINGS_TG_CONFIRM_DISABLE = "⚠️ Выключить интерактивный бот?\nWebhook будет удалён."
SETTINGS_TG_CONFIRM_TOKEN = "⚠️ Заменить токен бота?\nСтарый перестанет работать."
SETTINGS_TG_CONFIRM_WEBHOOK_DELETE = "⚠️ Удалить webhook?\nБот перестанет принимать команды."
SETTINGS_TG_BTN_CONFIRM_TOKEN = "✅ Подтвердить"
SETTINGS_TG_USERNAME_SAVED = "✅ Username сохранён."
SETTINGS_TG_CHAT_SAVED = "✅ Chat ID сохранён."
SETTINGS_TG_AGE_SAVED = "✅ Max auth age: {age} сек."
SETTINGS_TG_WEBHOOK_REGISTERED = "✅ Webhook зарегистрирован."
SETTINGS_TG_WEBHOOK_DELETED = "✅ Webhook удалён."
SETTINGS_TG_WEBHOOK_URL_UNREADABLE_ERROR = "Неизвестная ошибка Telegram API."

# --- Relay transport in bot settings ---
BTN_TG_RELAY_STATUS = "📡 Статус опроса через узел"
TG_SETTINGS_BODY_RELAY = (
    "{title}\n\n"
    "Токен: {token_icon} {token_state}\n"
    "Username: <code>{username}</code>\n"
    "Max auth age: <code>{max_age}</code> сек\n"
    "Chat ID: <code>{chat_id}</code>\n"
    "Уведомления: <b>{notify}</b>\n"
    "TG при бэкапе: <b>{notify_backup}</b>\n"
    "Интерактив: <b>{interactive}</b>\n"
    "Опрос Telegram: <b>через узел</b> ({relay_state})\n"
    "Mini App: <code>{mini_app_url}</code>"
)
TG_RELAY_STATE_OK = "работает"
TG_RELAY_STATE_PENDING = "ожидает запуска"
TG_RELAY_STATE_ERROR = "ошибка"
TG_RELAY_STATUS_TITLE = "📡 <b>Опрос Telegram через узел</b>"
TG_RELAY_NODE_LINE = "Последний узел: <code>{value}</code>"
TG_RELAY_LAST_OK_LINE = "Последний успешный опрос: <code>{value}</code>"
TG_RELAY_LAST_ERROR_LINE = "Последняя ошибка: {value}"
SETTINGS_TG_RELAY_NO_WEBHOOK = (
    "В режиме опроса через узел webhook не используется — регистрация и удаление недоступны."
)
