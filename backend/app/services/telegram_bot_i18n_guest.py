"""Гостевой вход в Telegram."""

BTN_HOW = "Как подключиться"
WELCOME = "Добро пожаловать!"
OPEN = "Запросите доступ и дождитесь решения администратора."
CLOSED = "Приём новых заявок закрыт."
LINK = "Уже есть аккаунт? Получите код в профиле панели и привяжите Telegram."
HOW = "Когда получите доступ, нажмите «Подключить VPN» и выберите систему устройства. Бот пришлёт файл и инструкцию по установке."
STATUS = {
    "pending": "Заявка на рассмотрении. Дождитесь решения администратора.",
    "approved": "Заявка одобрена.",
    "rejected": "Заявка отклонена.",
    "expired": "Срок заявки истёк.",
    "cancelled": "Заявка отменена.",
    "none": "Заявок пока нет.",
}
TITLE = "Заявка №{number} · {date} UTC"
CANCEL = "Отменить заявку"
CONFIRM = "Отменить заявку №{number}? Администратор больше не сможет её одобрить."
YES = "Да, отменить"
NO = "Оставить заявку"
ADMIN_CANCELLED = "Заявитель отменил заявку №{number}."


def rejection_reason(item) -> str:
    """Only public bot choices are safe for the widget's persistent chat data."""
    from app.services.telegram_bot_i18n import REJECT_REASONS

    if getattr(item, "status", None) != "rejected" or getattr(item, "request_type", None) != "new_user":
        return ""
    reason = getattr(item, "reject_reason", None)
    if any(code != "other" and label == reason for code, label in REJECT_REASONS.items()):
        return f"Причина отказа — {reason}."
    return ""
