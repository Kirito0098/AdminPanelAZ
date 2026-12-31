# Карта продукта для полного редизайна

Снято с ветки `release/2.28.1` 29.12.2026 по коду и руководствам, выбор узла обновлён по `release/2.29.0`. Карта отвечает на вопрос «что продукт обязан уметь», а не «как он выглядит». Нынешние страницы, вкладки, меню, цвета и компоненты вынесены в приложение А и **не являются требованием**.

Как читать: разделы 1–4 дают основу (люди, объекты, правила), 5 — полный перечень возможностей, 6–8 — живые данные, опасные действия и внешние ограничения, 9 — что можно менять свободно, 10 — что решить до макетов.

Технический справочник по коду: `docs/PROJECT_MAP.md`.

---

## 1. Что это за продукт

Панель управления VPN-сервером AntiZapret: выдаёт доступ людям, следит за серверами, решает, какой трафик идёт через VPN. Ставится бесплатно на чужие серверы, поэтому один интерфейс служит трём разным ситуациям:

| Сценарий установки | Масштаб | Что важно |
|---|---|---|
| **Домашний** | один сервер, семья | выдать файл, увидеть, что всё работает |
| **Коммерческий** | десятки и сотни абонентов, несколько серверов | сроки, оплата, заявки, массовые действия, поддержка |
| **Только панель** | слабый VPS, VPN на других машинах | минимум фоновой нагрузки, почти все разделы выключены |

Сценарий определяет, какие модули включены. Значит, интерфейс обязан выглядеть цельным и с 5 разделами, и с 15.

### Четыре отдельные поверхности

| Поверхность | Кто | Вход | Устройство |
|---|---|---|---|
| **Веб-панель** | администратор, пользователь | логин + 2FA / passkey / Telegram | компьютер и телефон |
| **Клиентский портал** `/p/<токен>` | абонент | без входа, по ссылке | в основном телефон |
| **Telegram Mini App** | администратор и абонент | автоматически через Telegram | телефон |
| **Telegram-бот** | администратор и абонент | привязанный Telegram | чат: кнопки, карточки, файлы |

Есть ещё экран блокировки по IP, принудительная смена пароля и экран «сервер недоступен».

---

## 2. Люди и их задачи

### Администратор
Частое (ежедневно): выдать или продлить доступ; понять, почему у человека не работает; ответить на заявку или сообщение; убедиться, что серверы живы.
Редкое (раз в недели): добавить сервер, поменять маршрутизацию, обновить панель, восстановить копию.
Аварийное: сервер упал, перегруз, чужой вход, сломалась маршрутизация.

### Пользователь панели (роль `user`)
Видит свои конфиги на всех серверах, скачивает их, получает ссылку на портал, видит свой трафик, меняет профиль, пароль и защиту входа. Создаёт и удаляет конфиги, только если разрешено и есть квота. Чужие конфиги — только просмотр и скачивание по старым разрешениям.

### Абонент без входа в панель
Та же учётная запись, у которой вход в панель выключен. Живёт в боте, Mini App и на портале: установить приложение, получить файл, узнать срок и остаток трафика, продлить, написать администратору.

> **Главная путаница нынешней модели.** «Клиент» (VPN-профиль), «абонент» (человек) и «пользователь панели» (учётная запись) — это три слова для двух объектов: абонент и пользователь панели хранятся в одной таблице `users`. В редизайне это стоит разрешить первым.

---

## 3. Объекты и их состояния

```
Человек (User) ──владеет──> VPN-профиль (VpnConfig) ──живёт на──> Узел (Node)
   │ срок, лимит, квота,        │ протокол, политика доступа,        │ входит в
   │ права, план, видимость     │ теги, трафик, сертификат           ▼
   ├── Заявка                   └── Ссылка портала c_…            HA-группа
   ├── Сообщение                                                  (основной + реплики)
   ├── Ссылка портала u_…       Провайдер маршрутов ──списки──> Узел
   └── Активация ключа <── Ключ продления
```

| Объект | Ключевые свойства | Состояния |
|---|---|---|
| **Человек** | роль, срок «до», лимит трафика (общий на все профили), квота, права создавать и управлять, план выдачи (серверы × протоколы × число), видимость профилей, Telegram, заметка, вход в панель | активный · истекает (≤ 7 дней) · истёк · приостановлен (с причиной, видимой или нет) · отключён · применяется · требует внимания (выдача прошла частично) · без набора · удаляется; отдельно: в сети, лимит исчерпан |
| **VPN-профиль** | имя (латиница, цифры, `_`, `-`, до 32), протокол, узел, владелец, описание, теги, свой срок, свой лимит за период, срок сертификата (OpenVPN), TTL (AWG 2.0) | в сети / нет · временно заблокирован (до даты) · заблокирован постоянно · истёк срок · лимит исчерпан · сертификат истекает · без владельца · есть на сервере, но не в панели |
| **Узел** | вид (VPN / прокси), локальный или удалённый, адрес, способ связи, версия агента, адреса подключения, название для портала | в сети · не в сети (с какого времени, последняя ошибка) · неизвестно; роль: активный (открыт в этой вкладке), основной узел для пользователей (один на панель), основной узел HA-группы, реплика |
| **HA-группа** | основной узел, реплики, домены, режим ручной / авто | ждёт первой синхронизации · репликация идёт · OK · расхождения · ошибка |
| **Заявка** | новый пользователь / ещё конфиг / продление; комментарий, чек об оплате | ожидает · одобрена · отклонена (с причиной и паузой до повторной) |
| **Сообщение** | направление, текст, вложение | прочитано / нет, у каждой стороны |
| **Ключ продления** | дней, протоколы, число активаций, кому можно, срок самого ключа | новый · частично · активирован / исчерпан · отозван · просрочен |
| **Ссылка портала** | на один профиль или на человека | действует · отозвана · истекла |
| **Провайдер маршрутов** | число адресов, источник, аномалия | включён / нет на узле; база: свежая, частичная, ошибка |
| **Уведомление** | категория (безопасность, узлы, службы, задачи, заявки), важность | непрочитано · прочитано · скрыто · отложено |
| **Правило алерта** | метрика, порог, узел, пауза | включено · сработало · восстановилось |
| **Фоновая задача** | тип, этап, процент | в очереди · идёт · готово · готово частично · ошибка |
| **Резервная копия** | дата, состав, узел-источник | полная · неполная |

**Протоколы:** OpenVPN, WG/AWG 1.5 (WireGuard и AmneziaWG — один профиль, разные файлы), AWG 2.0. У каждого два маршрута: «только заблокированные сайты» (AntiZapret) и «весь трафик». У OpenVPN ещё UDP / TCP. Поэтому у одного профиля много файлов, а человеку нужен один.

---

## 4. Правила, которые интерфейс обязан соблюдать

1. **Активный узел.** Почти все действия с профилями, маршрутами, протоколами и файлами идут на выбранный узел. Администратор веб-панели выбирает его сам, отдельно в каждой вкладке; если выбранный узел стал недоступен для работы, сервер отвечает 409 `work_node_unavailable`. Обычные пользователи, бот и Mini App работают с **основным узлом для пользователей**, одним на всю панель; если его сменили, пользователь получает 409 `active_node_changed`. Новый дизайн должен всегда показывать, на какой узел уйдёт действие, и не смешивать «открыть узел у себя» со сменой узла для всех.
2. **Реплика только для чтения.** Клиенты, маршруты, файлы, настройки OpenVPN меняются только на основном узле. Исключения: AZ-WARP и Buffer Guard настраиваются на каждом сервере.
3. **Модули.** 50 переключателей: 30 разделов и 20 фоновых задач. Выключенный модуль убирает раздел, действия и API. Хотя бы один протокол всегда включён. В коммерческом сценарии 7 модулей закреплены.
4. **Срок человека главнее срока профиля.** Смена срока человека меняет все его профили; отличающийся срок профиля требует явного подтверждения (409 `access_until_conflict`). Срок кончается в 23:59:59 по часовому поясу панели.
5. **Причины блокировки независимы.** Срок, лимит, приостановка, ручная временная и постоянная блокировка снимаются по отдельности. Интерфейс должен показывать, какая именно действует.
6. **Два разных лимита трафика.** У человека общий на все профили и серверы; у профиля свой, за период, на каждом узле отдельно.
7. **Видимость профилей.** Общее правило или личное определяет, какие маршруты, протоколы и файлы видит человек во всех каналах.
8. **Частичный успех — норма.** Операция на нескольких узлах может пройти не везде. Нужен результат «где получилось, где нет, что повторить».
9. **Неизвестно ≠ нет.** Узел не в сети: показывать «нет данных» и время последних, а не ноль.
10. **Сохранить ≠ применить.** Правка маршрутов и списков попадает на сервер отдельным шагом, который занимает минуты и может прервать соединения.
11. **Версия агента.** Часть функций недоступна на старом агенте узла; нужно объяснение и путь к обновлению.

---

## 5. Полный перечень возможностей

Метка в скобках — модуль, без которого возможности нет. Без метки — есть всегда.

### 5.1 Доступ людей

**Люди** (`user_provisioning`; учётные записи панели — `user_management`)
- список: поиск, фильтры по состоянию, сортировка, карточки или таблица, статистика, экспорт CSV
- создать: из шаблона, вручную, без профилей, на основе уже существующих профилей
- срок: дата, +30 / +60 дней, свой срок, бессрочно
- приостановить с причиной (показывать человеку или нет), вернуть
- лимит трафика, сброс счётчика, графики расхода
- план: сколько профилей, на каких серверах, по каким протоколам; добавить или убрать имя; выключить или удалить отдельный профиль, скачать файл
- права: создавать, управлять, квота, напоминания, видимость, отзыв старого доступа к чужим профилям
- учётная запись: роль, вход в панель, пароль, код привязки Telegram, отвязка, заметка, история
- удалить: с выбором судьбы профилей; если сервер недоступен — удаление ждёт и повторяется
- массово: продлить, приостановить, вернуть, лимит, удалить (со словом «УДАЛИТЬ»), выдать / снять / перенести серверы с предпросмотром, уведомить; отчёт по итогам
- шаблоны выдачи: серверы, протоколы, число, квота, лимит, срок, шаблон по умолчанию
- общие правила: видимость, квота, число созданий за окно, хранение профилей после истечения (0, 1, 2, 3, 6, 12 мес.)

**Заявки** (`user_provisioning`, приходят из Telegram)
- три вида; одобрить с параметрами, отклонить с причиной, открыть чек, снять паузу после отказа, настроить паузу

**Сообщения** (`user_messaging`)
- список диалогов, непрочитанные, переписка, вложения, написать первым

**Ключи продления** (`unlock_codes`)
- создать (дни, протоколы, число активаций, для кого, срок ключа, комментарий), список, отозвать, кто активировал

**Ссылки портала** (`client_portal`)
- создать, скопировать, перевыпустить, отозвать — на профиль и на человека
- настройка: поддомен, название, срок ссылки, ссылки на приложения, проверка готовности, публикация

### 5.2 VPN-профили
Протоколы включаются отдельно: `openvpn`, `wireguard`, `amneziawg`, `awg2`. Модуль `clients_page` прячет только пункт меню, сами возможности остаются.

- список по узлу: поиск, протокол, состояние, теги, трафик за 1 / 7 / 30 / 90 дней / всё время
- создать: имя, один или несколько протоколов, срок сертификата, TTL, срок, владелец, лимит
- скачать нужный файл, выбрать группу OpenVPN (UDP / TCP)
- изменить описание, владельца, теги, срок; взять срок владельца; обновить сертификат
- заблокировать временно или навсегда, разблокировать, разорвать одну или все сессии (OpenVPN)
- лимит: задать за период, снять
- удалить; массовые действия над выбранными
- синхронизировать с сервером (с вопросом о пропавших), импорт и экспорт CSV, предупреждение о неучтённых профилях

### 5.3 Наблюдение
- **сейчас** (`logs_dashboard`): кто в сети, IP, город, провайдер, скорость, длительность; по профилям или по людям; фильтры; разорвать, заблокировать на 5 / 15 / 60 мин; один узел или все; HA со слиянием или по узлам; домашний IP за прокси
- **инциденты**: узлы не в сети, упавшие службы, сработавшие правила, ошибки маршрутов; история правил за 7 дней
- **службы**: состояние служб узла, перезапуск
- **трафик** (`traffic_sync`): расход по профилям и людям, доля, период, график, сессии и адреса, бывшие и ни разу не подключавшиеся, сброс по протоколу; сумма по HA-группе. Единственный блок наблюдения, доступный роли `user` (свои профили и доступные по старым разрешениям)
- **ресурсы** (`server_monitor`, `logs_dashboard`): CPU, память, диск, load, uptime живьём; история 1 / 7 / 30 дней; сетевые интерфейсы; отдельно узел, сама панель и хост
- **журналы** (`logs_dashboard`, `action_logs`): события OpenVPN, сокеты, действия администраторов, уведомления; поиск, уровень, хвост, копирование, скачивание

### 5.4 Серверы

**Узлы** (`nodes`)
- добавить VPN или прокси, изменить, удалить (окно показывает, сколько профилей исчезнет из панели), открыть в своей вкладке, сделать основным для пользователей (отдельное действие с подтверждением), проверить связь
- способ связи: HTTP, HTTPS+mTLS, SSH (`node_ssh_transport`) с проверкой перед сменой и подтверждением отпечатка
- сменить ключ, перезапустить агент, обновить агент: один или несколько по очереди
- адреса подключения (несколько), multihome, история ресурсов

**Резервирование (HA)**
- группа: основной, реплики, домены, режим; полная синхронизация, проверка, повтор недошедших настроек, расформирование; отчёт о расхождениях
- второй IP в DNS добавляют у регистратора только после успешной проверки

**Прокси** (`proxy_nodes`)
- состояние, адрес назначения, привязка к серверу или группе, соответствие портов и домашних IP, разрешение прокси на VPN-узле

### 5.5 Маршрутизация и протоколы

**Списки маршрутов** (`routing`) — цепочка из четырёх шагов: загрузить базу → собрать списки → развернуть на узлы → включить провайдеров и применить
- обновить из интернета или взять готовую базу с GitHub; расписание; свои ASN / CIDR; очистить базу
- оценка без записи, бюджет маршрутов (предел iOS 900), предпросмотр разницы по узлам, развёртывание, откат
- включить / выключить провайдера, фильтры, правка списка; анализ лога DPI с рекомендациями; готовые файлы для Keenetic, MikroTik, TP-Link

**AntiZapret** (`antizapret_config`) — 39 параметров: какие сервисы и облака через VPN, блокировка рекламы, резервные порты, встроенный WARP, защита сервера, подсети, очистка списков, адреса подключения

**OpenVPN** (`openvpn`) — несколько адресов, multihome, DNS-серверы, ответ AAAA, один профиль на многих устройствах, подробные логи, MTU, DCO, протоколы, патч, Buffer Guard (режим, пороги, события, ручная проверка)

**AZ-WARP** (`warper`) — установка и обновление с живым логом, включение, домены, каталог готовых списков, IP-подсети и режим, шесть способов выхода (WARP, Slave, WireGuard, VLESS, Hysteria2, OpenVPN), сеть, sing-box, статус, трафик, логи, самопроверка

**AWG 2.0** (`awg2`) — установка с живым логом, состояние, профиль обфускации (смена временно закрыта), копия и восстановление слоя, обновление маршрутов клиентов

**Файлы AntiZapret** (`edit_files`) — группы: сайты, IP, реклама, WARP, DNS; правка, разница, сохранить, сохранить и применить, перенос на другие серверы

### 5.6 Сама панель
- **мой профиль** (все роли): тема, часовой пояс, пароль, 2FA и резервные коды, passkey, привязка Telegram; админу — расписание сводок
- **защита входа** (`security`): список IP, временный доступ, баны, сессии и отзыв, ротация секретов, вебхуки, журнал во внешнюю систему
- **адрес и HTTPS** (`vpn_network`): мастер публикации, домен, сертификат, подпуть, DDNS, Cloudflare; после смены домена панель может открыться по другому адресу
- **копии** (`backups`): создать, скачать, загрузить, восстановить с выбором узла, откат восстановления, расписание, отправка в Telegram
- **нагрузка и правила**: пороги CPU / RAM, правила алертов
- **уведомления в панели**: какие категории показывать какому администратору
- **обслуживание** (`maintenance`): применить всё, пересоздать профили, перезапуск службы, перезагрузка ОС с отсчётом и отменой, сроки хранения, база стран
- **модули и сценарии**: переключатели, предпросмотр сценария, снятие замков
- **обновление** (`system_updates`), **пересборка и перезапуск** (`panel_ops`), **проверка работы** (`diagnostics_tests`)
- **выдача файлов** (`qr_downloads`): файлы для роутеров, публичная ссылка

### 5.7 Telegram (`telegram`)
- бот и вход: токен, способ входа, проверка; Mini App; подключение команд; лимит команд; связь через узел, если Telegram недоступен напрямую; привязанные аккаунты
- уведомления: получатели, события, порог «узел не в сети», тест каждого события, сводки текстом и картинкой
- **бот**, все: `/start` `/help` `/link` `/myconfigs` `/configs` `/config` `/traffic` `/portal` `/admin`; администратор: `/status` `/settings` `/nodes` `/cidr` `/warper` `/awg2` `/unlock`
- **бот**, абонент: файл профиля, ссылка портала, заявка, оплата с фото чека, ключ продления, чат
- **карточки бота** (`telegram_widgets`): живое меню, заявка и портал обновляются в том же сообщении; без модуля — обычные сообщения с кнопками
- **Mini App**, абонент: конфиги, ссылка портала, ключ, чат, настройки; администратор: ещё люди, заявки, ключи, выбор узла

### 5.8 Клиентский портал
- статус, срок, трафик; закрытый доступ с причиной и доступным действием (ключ, запрос, оплата, связь)
- выбор сервера и профиля, если их несколько
- три шага: приложение для своей ОС → один рекомендуемый файл (остальные свёрнуты) → как подключиться
- ключ продления; сообщение администратора; мёртвая ссылка; часть серверов не отвечает

---

## 6. Живые данные и долгие операции

| Что | Как приходит |
|---|---|
| подключения и инциденты, уведомления, логи установки AZ-WARP и AWG 2.0 | поток SSE |
| нагрузка хоста | WebSocket, примерно раз в 2 с |
| заявки, непрочитанные, чат, HA, статус узлов | опрос, пока вкладка видна |

**Долгие операции** идут в фоне и переживают закрытие страницы: обновление и пересборка панели, публикация адреса, применение маршрутов, все шаги CIDR, полная синхронизация HA, обновление узлов, массовые операции, импорт CSV, выдача и удаление абонента. Часть взаимно исключается: второй запуск получает 409 с номером идущей задачи.

Дизайну нужны: общее место для идущих задач, этап и процент, результат после возвращения на страницу, состояние «панель перезапускается».

**Обязательные состояния любого экрана:** загрузка · пусто (впервые) · пусто (фильтр) · ошибка с повтором · данные устарели · узел недоступен · реплика, только чтение · модуль выключен · не установлено на узле · нет прав · агент устарел.

---

## 7. Опасные действия

| Уровень | Действия | Сейчас |
|---|---|---|
| **Необратимо** | удаление людей и профилей, сброс трафика, очистка базы, полная синхронизация (перезаписывает реплику) | подтверждение; массовое удаление — ввод слова |
| **Обрывает связь у людей** | применить маршруты, перезапуск служб, MTU / DCO / протоколы, перезагрузка ОС | подтверждение; перезагрузка — `REBOOT` и отсчёт |
| **Может закрыть доступ самому себе** | список IP, смена домена, ротация секретов, отключение входа | предупреждение, предпросмотр |
| **Отзывает выданное** | перевыпуск ссылки, отзыв ключа и сессии, обновление сертификата | подтверждение |

---

## 8. Внешние ограничения (дизайн их не отменяет)

- **Нейтральный вход.** До входа ни страница, ни код панели и Mini App не выдают, что это VPN: сборка падает на словах вроде VPN, OpenVPN, WireGuard, proxy.
- **CSP.** Без встроенных стилей с динамическими значениями и сторонних скриптов; шрифты и картинки лучше держать у себя.
- **Любой адрес.** Панель может жить в подпути (`/panel`); портал — на отдельном поддомене.
- **HTTP допустим.** Сразу после установки панель открывается по `http://IP:порт`: часть функций браузера (буфер обмена, passkey) недоступна.
- **Слабые серверы.** 1–2 ГБ памяти, поэтому тяжёлую графику и частые опросы не закладывать.
- **Язык.** Только русский, переводов нет; длинные слова и технические имена должны помещаться.
- **Темы.** Светлая и тёмная, выбор хранится в профиле; Mini App живёт внутри Telegram.
- **Ссылки наружу.** Адреса `/p/…`, `/login`, `/settings/<раздел>` и старые переадресации есть в закладках, письмах и сообщениях бота: новые адреса потребуют переадресаций.
- **Обновление на чужих серверах.** Редизайн придёт всем установкам обычным обновлением, без ручных действий.
- **Доступность.** Клавиатура, контраст 4.5:1, цели касания, фокус в диалогах.

---

## 9. Что можно менять свободно

Меню и состав разделов, названия, вкладки против отдельных страниц, карточки против таблиц, цвета, шрифты, сетка, иконки, плотность, графики, порядок шагов, набор компонентов, единый или раздельный дизайн поверхностей.

Серверная часть (462 метода HTTP в роутерах и один WebSocket) от вида не зависит: редизайн возможен без её переделки. Новые методы понадобятся, если экран собирает данные иначе, например единая сводка по человеку на всех узлах.

**Где функции сейчас разорваны** (повод для новой структуры, а не образец):
- человек и доступ: «Клиенты», «Абоненты», «Пользователи панели», «Портал и коды»
- продление: срок человека, срок профиля, сертификат, ключ, заявка — пять мест
- уведомления: колокольчик, Telegram, пороги, правила, порог узла, расписание сводок
- WARP: встроенный в AntiZapret, списки в файлах и отдельный AZ-WARP
- маршруты: провайдеры, параметры AntiZapret, файлы
- «здоровье»: инциденты, службы, ресурсы, узлы, проверка работы

---

## 10. Что решить до макетов

1. **Объём первого этапа.** Рекомендую начать с веб-панели и портала; Mini App берёт примитивы из панели, поэтому изменится вместе с ними.
2. **Центр продукта.** Человек или сервер? Рекомендую человека, а узел сделать свойством и фильтром. Для домашнего сценария без модуля «Абоненты» нужен упрощённый вид.
3. **Словарь.** Рекомендую «Люди» (учётная запись любого вида) и «Профили» (VPN-файл); слово «клиент» убрать.
4. **Обычное и экспертное.** MTU, DCO, sing-box, CIDR нужны редко: отделить от ежедневной работы.
5. **Способ замены.** Рекомендую по разделам, а не всё разом: установок много, откатить целый новый интерфейс трудно.

---

## Приложение А. Где это сейчас (только для сверки полноты)

| Сейчас | Раздел карты |
|---|---|
| `/` Клиенты | 5.2 |
| `/users`, `/users/:id`, `/subscription` | 5.1 |
| `/messages` | 5.1 |
| `/monitoring` (подключения, службы, трафик, ресурсы, журналы) | 5.3 |
| `/nodes`, `/proxy` | 5.4 |
| `/routing`, `/protocols/antizapret`, `openvpn`, `warper`, `awg2`, `/edit-files` | 5.5 |
| `/settings/*` (14 разделов) | 5.6 |
| `/telegram` | 5.7 |
| `/p/:token` | 5.8 |
| `/login`, смена пароля, блокировка IP | 1, 5.6 |
| Mini App: `/configs`, `/clients`, `/requests`, `/messages`, `/unlock-codes`, `/settings` | 5.7 |
| Переадресации: `/traffic`, `/logs`, `/server-monitor`, `/antizapret`, `/warper`, `/awg2` | 8 |

## Приложение Б. Все методы API по модулям

Снято из кода роутеров (проверки `/health` и `/health/deep` заданы отдельно в `main.py`); префикс `/api` опущен, у Mini App — `/api/tg-mini`.


**alert_rules.py (5)**

- `GET /alert-rules/metrics`
- `GET /alert-rules`
- `POST /alert-rules`
- `PATCH /alert-rules/{rule_id}`
- `DELETE /alert-rules/{rule_id}`

**auth.py (25)**

- `GET /auth/captcha`
- `GET /auth/captcha/required`
- `GET /auth/telegram/config`
- `GET /auth/telegram/oidc/start`
- `GET /auth/telegram/oidc/callback`
- `GET /auth/telegram`
- `POST /auth/login`
- `POST /auth/login/json`
- `POST /auth/login/2fa`
- `POST /auth/refresh`
- `POST /auth/logout`
- `GET /auth/me`
- `POST /auth/change-password`
- `GET /auth/2fa/status`
- `POST /auth/2fa/setup`
- `POST /auth/2fa/enable`
- `POST /auth/2fa/disable`
- `POST /auth/2fa/regenerate-backup-codes`
- `POST /auth/passkeys/register/options`
- `POST /auth/passkeys/register/verify`
- `GET /auth/passkeys`
- `PATCH /auth/passkeys/{credential_id}`
- `DELETE /auth/passkeys/{credential_id}`
- `POST /auth/login/passkey/options`
- `POST /auth/login/passkey/verify`

**awg2.py (9)**

- `GET /awg2/health`
- `GET /awg2/status`
- `POST /awg2/clients/routes/refresh`
- `POST /awg2/backup`
- `POST /awg2/restore`
- `GET /awg2/obfuscation`
- `POST /awg2/obfuscation/regenerate`
- `POST /awg2/obfuscation/apply`
- `GET /awg2/install/stream`

**backups.py (11)**

- `GET /backups`
- `GET /backups/settings`
- `PATCH /backups/settings`
- `POST /backups/create`
- `POST /backups/upload`
- `POST /backups/restore`
- `GET /backups/pre-restore`
- `POST /backups/pre-restore/{snapshot_id}/restore`
- `DELETE /backups/pre-restore/{snapshot_id}`
- `DELETE /backups/{file_name}`
- `GET /backups/{file_name}/download`

**cidr_db.py (19)**

- `GET /routing/cidr-db/schedule`
- `PATCH /routing/cidr-db/schedule`
- `GET /routing/cidr-db/status`
- `GET /routing/cidr-db/status/summary`
- `GET /routing/cidr-db/tasks/{task_id}`
- `POST /routing/cidr-db/refresh`
- `POST /routing/cidr-db/snapshot/download`
- `POST /routing/cidr-db/generate`
- `POST /routing/cidr-db/deploy/preview`
- `POST /routing/cidr-db/rollback`
- `POST /routing/cidr-db/providers/{provider_key}/custom`
- `GET /routing/cidr-db/providers/{provider_key}/custom`
- `POST /routing/cidr-db/providers/{provider_key}/custom/remove`
- `POST /routing/cidr-db/deploy`
- `POST /routing/cidr-db/clear`
- `GET /routing/cidr-db/antifilter/status`
- `POST /routing/cidr-db/antifilter/refresh`
- `GET /routing/cidr-db/route-budget`
- `POST /routing/cidr-db/analyze-dpi`

**client_access.py (26)**

- `GET /client-access/policies`
- `POST /client-access/policies`
- `GET /client-access/openvpn/{client_name}`
- `POST /client-access/openvpn/temp-block`
- `POST /client-access/openvpn/permanent-block`
- `POST /client-access/openvpn/unblock`
- `POST /client-access/openvpn/disconnect`
- `POST /client-access/openvpn/disconnect-session`
- `GET /client-access/wireguard/{client_name}`
- `POST /client-access/wireguard/set-expiry`
- `PATCH /client-access/openvpn/{client_name}/access-until`
- `PATCH /client-access/wireguard/{client_name}/access-until`
- `PATCH /client-access/amneziawg2/{client_name}/access-until`
- `POST /client-access/{client_name}/access-until/sync-from-owner`
- `POST /client-access/wireguard/temp-block`
- `POST /client-access/wireguard/permanent-block`
- `POST /client-access/wireguard/unblock`
- `POST /client-access/amneziawg2/temp-block`
- `POST /client-access/amneziawg2/permanent-block`
- `POST /client-access/amneziawg2/unblock`
- `POST /client-access/amneziawg2/set-traffic-limit`
- `POST /client-access/amneziawg2/clear-traffic-limit`
- `POST /client-access/openvpn/set-traffic-limit`
- `POST /client-access/openvpn/clear-traffic-limit`
- `POST /client-access/wireguard/set-traffic-limit`
- `POST /client-access/wireguard/clear-traffic-limit`

**client_portal.py (9)**

- `GET /portal/app-links`
- `PUT /portal/app-links`
- `POST /portal/clients/{client_name}/link`
- `POST /portal/clients/{client_name}/rotate`
- `POST /portal/clients/{client_name}/revoke`
- `GET /portal/users/{user_id}/link`
- `POST /portal/users/{user_id}/link`
- `POST /portal/users/{user_id}/rotate`
- `POST /portal/users/{user_id}/revoke`

**config_tags.py (5)**

- `GET /config-tags`
- `POST /config-tags`
- `PATCH /config-tags/{tag_id}`
- `DELETE /config-tags/{tag_id}`
- `PUT /config-tags/configs/{config_id}/tags`

**configs.py (16)**

- `GET /configs/quota`
- `GET /configs/visible-vpn-profiles`
- `GET /configs/unmanaged`
- `GET /configs/assignable`
- `GET /configs`
- `GET /configs/profile-files`
- `GET /configs/openvpn-group`
- `PUT /configs/openvpn-group`
- `GET /configs/export`
- `POST /configs/import`
- `POST /configs`
- `GET /configs/{config_id}/profile-file`
- `GET /configs/{config_id}`
- `PATCH /configs/{config_id}`
- `DELETE /configs/{config_id}`
- `POST /configs/sync`

**configs_bulk.py (1)**

- `POST /configs/bulk`

**dns_aaaa.py (2)**

- `GET /dns-aaaa`
- `PUT /dns-aaaa`

**dns_servers.py (2)**

- `GET /dns-servers`
- `PUT /dns-servers`

**edit_files.py (5)**

- `GET /edit-files`
- `GET /edit-files/{file_key}`
- `PUT /edit-files/{file_key}`
- `POST /edit-files/batch`
- `POST /edit-files/transfer`

**feature_toggles.py (7)**

- `GET /feature-toggles`
- `PUT /feature-toggles`
- `GET /feature-toggles/presets`
- `POST /feature-toggles/preview-preset`
- `POST /feature-toggles/apply-preset`
- `POST /feature-toggles/clear-locks`
- `GET /feature-modules`

**legacy_gone.py (4)**

- `GET /configs/{config_id}/download`
- `GET /configs/{config_id}/qr`
- `GET /public/qr-download/{token}`
- `POST /public/qr-download/{token}`

**logs.py (5)**

- `GET /logs/actions`
- `GET /logs/action-logs/export`
- `GET /logs/connections`
- `GET /logs/openvpn-events`
- `GET /logs/openvpn-sockets`

**maintenance.py (4)**

- `POST /settings/run-doall`
- `POST /settings/restart-service`
- `POST /maintenance/chat-attachments/purge`
- `GET /maintenance/geoip-status`

**me.py (2)**

- `POST /me/plan-configs`
- `DELETE /me/plan-configs/{index}`

**messages.py (7)**

- `GET /messages/threads`
- `GET /messages/unread-count`
- `GET /messages/{user_id}/unread`
- `GET /messages/{user_id}`
- `GET /messages/{user_id}/{message_id}/attachment`
- `POST /messages/{user_id}/read`
- `POST /messages/{user_id}`

**monitoring.py (7)**

- `GET /monitoring/overview`
- `GET /monitoring/incidents`
- `GET /monitoring/stream`
- `GET /monitoring/resource-history`
- `GET /monitoring/connection-history`
- `GET /monitoring/panel-resource-history`
- `GET /monitoring/panel-resource-current`

**node_sync.py (10)**

- `GET /nodes/sync-groups`
- `POST /nodes/sync-groups`
- `GET /nodes/sync-groups/{group_id}`
- `PUT /nodes/sync-groups/{group_id}`
- `DELETE /nodes/sync-groups/{group_id}`
- `GET /nodes/sync-groups/{group_id}/status`
- `POST /nodes/sync-groups/{group_id}/setup`
- `POST /nodes/sync-groups/{group_id}/apply-shared-domain`
- `POST /nodes/sync-groups/{group_id}/verify`
- `POST /nodes/sync-groups/{group_id}/retry-settings`

**nodes.py (28)**

- `POST /nodes/update-roll`
- `GET /nodes`
- `GET /nodes/geo-routing-hint`
- `POST /nodes`
- `GET /nodes/active`
- `GET /nodes/mtls/status`
- `GET /nodes/transports`
- `POST /nodes/ssh-host-key/discover`
- `GET /nodes/{node_id}`
- `PUT /nodes/{node_id}`
- `DELETE /nodes/{node_id}`
- `POST /nodes/{node_id}/health`
- `GET /nodes/{node_id}/proxy/status`
- `PUT /nodes/{node_id}/proxy/status`
- `PUT /nodes/{node_id}/proxy/destination`
- `PATCH /nodes/{node_id}/transport`
- `POST /nodes/{node_id}/transport/preflight`
- `GET /nodes/{node_id}/remote-hosts`
- `PUT /nodes/{node_id}/remote-hosts`
- `POST /nodes/{node_id}/remote-hosts/allow-first`
- `GET /nodes/{node_id}/openvpn-multihome`
- `PUT /nodes/{node_id}/openvpn-multihome`
- `POST /nodes/{node_id}/rotate-key`
- `POST /nodes/{node_id}/activate`
- `GET /nodes/{node_id}/resource-history`
- `GET /nodes/{node_id}/updates`
- `POST /nodes/{node_id}/update`
- `POST /nodes/{node_id}/restart-agent`

**notifications.py (8)**

- `GET /notifications`
- `GET /notifications/preferences`
- `PUT /notifications/preferences`
- `GET /notifications/admins`
- `PUT /notifications/admins/{user_id}`
- `POST /notifications/read`
- `POST /notifications/{notification_id}/state`
- `GET /notifications/stream`

**openvpn_buffer_guard.py (4)**

- `GET /openvpn-buffer-guard/settings`
- `PUT /openvpn-buffer-guard/settings`
- `GET /openvpn-buffer-guard/events`
- `POST /openvpn-buffer-guard/scan`

**openvpn_tuning.py (6)**

- `GET /openvpn-tuning`
- `PUT /openvpn-tuning`
- `PUT /openvpn-tuning/mtu`
- `PUT /openvpn-tuning/dco`
- `PUT /openvpn-tuning/protocols`
- `POST /openvpn-tuning/patch`

**public_download.py (1)**

- `GET /public/route-download/{router}`

**public_portal.py (4)**

- `GET /public/portal/{token}`
- `GET /public/portal/{token}/download`
- `POST /public/portal/{token}/banner/dismiss`
- `POST /public/portal/{token}/redeem`

**routing.py (10)**

- `GET /routing/overview`
- `GET /routing/providers/{filename}`
- `PUT /routing/providers/{filename}`
- `POST /routing/providers/{filename}/enabled`
- `POST /routing/sync`
- `GET /routing/results`
- `GET /routing/results/{key}`
- `GET /routing/antizapret-settings`
- `PUT /routing/antizapret-settings`
- `POST /routing/apply`

**security.py (20)**

- `GET /security`
- `GET /security/portal-publish-status`
- `POST /security/portal-publish`
- `PATCH /security`
- `POST /security/temp-whitelist`
- `DELETE /security/temp-whitelist/{ip}`
- `GET /security/event-webhooks`
- `PATCH /security/event-webhooks`
- `GET /security/audit-stream`
- `PATCH /security/audit-stream`
- `POST /security/audit-stream/test`
- `GET /security/check-ip`
- `GET /security/scanner-bans`
- `POST /security/scanner-bans/unban`
- `POST /security/scanner-bans/clear`
- `GET /security/active-sessions`
- `DELETE /security/active-sessions/{session_id}`
- `GET /security/secrets-rotation`
- `POST /security/secrets-rotation/preview`
- `POST /security/secrets-rotation/apply`

**server_monitor.py (3)**

- `GET /server-monitor/metrics`
- `GET /server-monitor/bandwidth`
- `GET /server-monitor/interfaces`

**session.py (2)**

- `GET /session-heartbeat`
- `POST /stream-ticket`

**settings.py (13)**

- `GET /settings`
- `PATCH /settings`
- `POST /settings/recreate-profiles`
- `GET /settings/monitor`
- `PATCH /settings/monitor`
- `GET /settings/retention`
- `PATCH /settings/retention`
- `GET /settings/user-vpn-visibility-default`
- `PUT /settings/user-vpn-visibility-default`
- `GET /settings/user-grace`
- `PATCH /settings/user-grace`
- `GET /settings/self-service`
- `PATCH /settings/self-service`

**settings_cloudflare.py (3)**

- `GET /settings/cloudflare-proxy`
- `PATCH /settings/cloudflare-proxy`
- `POST /settings/cloudflare-proxy/refresh`

**settings_reboot.py (3)**

- `POST /settings/reboot`
- `GET /settings/reboot/pending`
- `POST /settings/reboot/{reboot_id}/cancel`

**settings_telegram.py (12)**

- `GET /settings/telegram`
- `PATCH /settings/telegram`
- `GET /settings/admin-notify`
- `PATCH /settings/admin-notify`
- `POST /settings/admin-notify/test`
- `POST /settings/admin-notify/test-event`
- `POST /settings/admin-notify/test-noc-report`
- `POST /settings/admin-notify/test-noc-image`
- `POST /settings/telegram/test`
- `POST /settings/telegram/webhook/register`
- `DELETE /settings/telegram/webhook`
- `PUT /settings/telegram/relay`

**settings_vpn_network.py (7)**

- `GET /settings/vpn-network`
- `GET /settings/vpn-network/domain-ssl`
- `GET /settings/vpn-network/port-status`
- `GET /settings/vpn-network/ddns`
- `PUT /settings/vpn-network/ddns`
- `POST /settings/vpn-network/ddns/update`
- `POST /settings/vpn-network/publish`

**site_diagnostics.py (2)**

- `POST /site-diagnostics/run`
- `POST /site-diagnostics/close-ip-access`

**system.py (8)**

- `GET /system/updates`
- `GET /system/latest-changelog`
- `POST /system/update`
- `GET /system/update/server-config`
- `POST /system/update/server-config`
- `GET /system/rebuild/preflight`
- `POST /system/rebuild`
- `POST /system/restart`

**tasks.py (1)**

- `GET /tasks/{task_id}`

**telegram_webhook.py (3)**

- `POST /telegram/webhook/{secret}`
- `GET /telegram/bot-info`
- `POST /telegram/link-code`

**tg_mini/auth.py (1)**

- `POST /auth`

**tg_mini/configs.py (3)**

- `GET /configs`
- `GET /configs/{config_id}/files`
- `POST /configs/{config_id}/send`

**tg_mini/me_configs.py (7)**

- `GET /me/configs`
- `GET /me/configs/{config_id}`
- `PATCH /me/configs/{config_id}`
- `DELETE /me/configs/{config_id}`
- `GET /me/tasks/{task_id}`
- `GET /me/configs/{config_id}/files`
- `POST /me/configs/{config_id}/send`

**tg_mini/me_portal.py (3)**

- `GET /me/portal-link`
- `POST /me/portal-link`
- `POST /me/portal-link/rotate`

**tg_mini/me_redeem.py (1)**

- `POST /me/redeem-code`

**tg_mini/messages.py (9)**

- `GET /me/messages`
- `POST /me/messages`
- `GET /me/messages/limits`
- `GET /me/messages/unread`
- `POST /me/messages/read`
- `GET /messages/threads`
- `GET /messages/unread-count`
- `GET /messages/{user_id}`
- `POST /messages/{user_id}`

**tg_mini/nodes.py (2)**

- `GET /nodes`
- `POST /nodes/{node_id}/activate`

**tg_mini/public.py (1)**

- `GET /config`

**tg_mini/settings.py (9)**

- `GET /settings`
- `GET /admin-notify`
- `PATCH /admin-notify`
- `POST /admin-notify/test`
- `GET /telegram-settings`
- `PATCH /telegram-settings`
- `GET /self-service`
- `PATCH /self-service`
- `POST /telegram-settings/test`

**traffic.py (8)**

- `GET /traffic/active-clients`
- `GET /traffic/overview`
- `GET /traffic/deleted-clients`
- `GET /traffic/never-connected-clients`
- `GET /traffic/chart`
- `GET /traffic/client-sessions`
- `POST /traffic/reset`
- `POST /traffic/delete-deleted-client`

**unlock_codes.py (3)**

- `GET /unlock-codes`
- `POST /unlock-codes`
- `POST /unlock-codes/{code_id}/revoke`

**users.py (42)**

- `GET /users`
- `GET /users/telegram-linked`
- `POST /users`
- `POST /users/provisioned`
- `POST /users/from-existing`
- `GET /users/presets`
- `POST /users/presets`
- `PUT /users/presets/{preset_id}`
- `DELETE /users/presets/{preset_id}`
- `GET /users/requests`
- `GET /users/requests/count`
- `GET /users/requests/cooldown`
- `PUT /users/requests/cooldown`
- `POST /users/requests/cooldown/release`
- `POST /users/requests/{request_id}/approve`
- `POST /users/requests/{request_id}/reject`
- `GET /users/requests/{request_id}/receipt`
- `POST /users/bulk/nodes/preview`
- `POST /users/bulk/nodes`
- `GET /users/bulk/nodes/tasks/{task_id}/report`
- `POST /users/bulk/notify`
- `GET /users/bulk/notify/tasks/{task_id}/report`
- `GET /users/{user_id}/history`
- `PATCH /users/{user_id}`
- `POST /users/{user_id}/suspend`
- `POST /users/{user_id}/resume`
- `POST /users/{user_id}/extend`
- `POST /users/{user_id}/traffic-counter/reset`
- `GET /users/{user_id}/provisioning`
- `PUT /users/{user_id}/provisioning`
- `POST /users/{user_id}/provisioning/configs`
- `DELETE /users/{user_id}/provisioning/configs/{index}`
- `GET /users/{user_id}/configs/{config_id}/files`
- `GET /users/{user_id}/configs/{config_id}/download`
- `POST /users/{user_id}/configs/{config_id}/access`
- `DELETE /users/{user_id}/configs/{config_id}`
- `GET /users/{user_id}/stats`
- `POST /users/{user_id}/telegram-link-code`
- `GET /users/{user_id}/config-access`
- `PUT /users/{user_id}/config-access`
- `POST /users/bulk`
- `DELETE /users/{user_id}`

**warper.py (54)**

- `GET /warper/health`
- `GET /warper/status`
- `GET /warper/doctor`
- `POST /warper/toggle`
- `GET /warper/domains`
- `POST /warper/domains`
- `POST /warper/domains/lists/{name}`
- `GET /warper/domains/text`
- `PUT /warper/domains/text`
- `DELETE /warper/domains/{domain:path}`
- `GET /warper/ip-ranges`
- `POST /warper/ip-ranges`
- `GET /warper/ip-ranges/text`
- `PUT /warper/ip-ranges/text`
- `DELETE /warper/ip-ranges/{cidr:path}`
- `POST /warper/ip-ranges/mode`
- `POST /warper/ip-ranges/export`
- `GET /warper/traffic`
- `GET /warper/logs`
- `GET /warper/settings/mode`
- `GET /warper/settings/options`
- `POST /warper/settings/mode/warp`
- `POST /warper/settings/mode/slave`
- `POST /warper/settings/mode/wg`
- `POST /warper/settings/mode/vless`
- `POST /warper/settings/mode/hy2`
- `POST /warper/settings/mode/openvpn`
- `POST /warper/settings/ovpn/forget`
- `PUT /warper/settings/autopatch`
- `POST /warper/resync`
- `POST /warper/kresd/restart`
- `POST /warper/domains/update-lists`
- `GET /warper/resolve`
- `PUT /warper/resolve`
- `POST /warper/resolve/sync`
- `POST /warper/resolve/clean`
- `GET /warper/ip-routes`
- `POST /warper/ip-routes/clear`
- `GET /warper/subnets`
- `GET /warper/singbox/status`
- `PUT /warper/settings/fullvpn`
- `PUT /warper/settings/subnet`
- `PUT /warper/settings/mtu`
- `PUT /warper/settings/log-level`
- `POST /warper/singbox/{action}`
- `GET /warper/catalog/search`
- `GET /warper/catalog/installed`
- `GET /warper/catalog/show/{name}`
- `POST /warper/catalog/add`
- `POST /warper/catalog/remove`
- `POST /warper/catalog/update`
- `POST /warper/catalog/refresh`
- `GET /warper/updates/check`
- `GET /warper/updates/stream`
- WebSocket `/server-monitor/ws`
