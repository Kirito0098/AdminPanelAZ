"""Subscriber-only Telegram screens and button labels."""

PLATFORMS = {"android": "Android", "ios": "iPhone / iPad", "windows": "Windows", "mac": "macOS", "linux": "Linux"}
CONNECT = "<b>Подключить VPN</b>\nНа каком устройстве будете пользоваться VPN?"
CHOOSE_PROFILE = "<b>{platform} · Выберите конфиг</b>\nЗатем выберите файл. Бот пришлёт его вместе с инструкцией."
CHOOSE_FILE = "<b>{name} · {platform}</b>\nВыберите файл для подключения. Никому его не пересылайте."
OTHER_OS = "Другая система"
OTHER_PROFILE = "Другой конфиг"
ACCESS = "<b>Мой доступ</b>\nДоступ {state}"
DEVICES = "<b>Устройства</b>\nДля нового устройства можно запросить отдельный конфиг у администратора."
QUOTA = "Мои конфиги · {count} из {limit}"
NO_QUOTA = "Мои конфиги · {count} · без ограничения"
NO_LIMIT = "Трафик · без общего лимита"
TRAFFIC = "Трафик · {used} из {limit}\nОсталось · {left}"
RENEW = "<b>Продлить доступ</b>\nТекущий доступ {state}"
RECEIPT_HINT = "Если уже оплатили, нажмите «Отправить чек» и прикрепите фото."
KEY_HINT = "Есть ключ от администратора? Нажмите «Ввести ключ»."
REQUEST = "Заявка №{number} · {state}"
REQUEST_STATES = {
    "pending": "на рассмотрении",
    "approved": "одобрена",
    "rejected": "отклонена",
    "expired": "срок истёк",
}
RECEIVED = "Чек получен. Бот сообщит о решении."
HISTORY = "История поддержки"
EMPTY = "Вы пока не обращались в поддержку."
ME = "Вы"
OPERATOR = "Поддержка"
WRITE = "Написать в поддержку"
OLDER = "Ранее"
LATEST = "К последним"
RETRY = "Ввести повторно"
ACCEPTED = "<b>Ключ принят</b> · +{days} дн."
FOREVER = "бессрочно"
UNTIL = "до {date}"
CONTINUE = "Читать дальше"
SUBSCRIBER_ONLY = "Эта кнопка доступна только абонентам. Откройте /start для своего меню."
