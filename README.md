# 🛡️ AdminPanel AntiZapret

Веб-панель для администрирования VPN-сервера [AntiZapret](https://github.com/GubernievS/AntiZapret-VPN)

[![GitHub](https://img.shields.io/badge/GitHub-Kirito0098%2FAdminPanelAZ-181717?style=for-the-badge&logo=github)](https://github.com/Kirito0098/AdminPanelAZ)
[![Version](https://img.shields.io/badge/Панель-2.28.0-blue?style=for-the-badge)](CHANGELOG.md)
[![Node agent](https://img.shields.io/badge/Node_agent-1.18.4-555?style=for-the-badge)](CHANGELOG.md)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](backend/)
[![React](https://img.shields.io/badge/Frontend-React-61DAFB?style=for-the-badge&logo=react&logoColor=black)](frontend/)

[🚀 Быстрый старт](#-быстрый-старт) · [✨ Возможности](#-возможности) · [🖼️ Обзор](#-обзор-панели) ·
[📖 Руководства](docs/README.md) · [💬 Пожелания и баги](https://claymore0098.fider.io/) · [🔐 Безопасность](SECURITY.md) · [📝 Changelog](CHANGELOG.md)

<p align="center">
  <img src="docs/assets/telegram-promo/01-hero-banner.png" alt="AdminPanel AntiZapret" width="900">
</p>

> [!NOTE]
> **Статус проекта**
> Проект **полностью перенесён** на новый стек: добавлен новый функционал, интерфейс и документация обновлены.
> Разработка **продолжается** — планируются новые возможности и улучшения.
> Предыдущая версия на Flask — [AdminAntizapret](https://github.com/Kirito0098/AdminAntizapret).

**Панель помогает администрировать VPN: клиенты, маршрутизация, мониторинг, бэкапы и Telegram.**

- **Пользователи и администраторы** — **[docs/README.md](docs/README.md)** — простые инструкции по каждому разделу
- **Все возможности подробно** — **[docs/vozmozhnosti.md](docs/vozmozhnosti.md)**
- **Разработчики** — [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md) · [HA / Node Sync](docs/NodeSync.md)

## 🖼️ Обзор панели

<p align="center">
  <img src="docs/assets/telegram-promo/02-features-overview.png" alt="Все модули AdminPanel AntiZapret" width="900">
</p>

| | | |
| --- | --- | --- |
| [<img src="docs/assets/telegram-promo/10-configurations.png" alt="Конфигурации" width="400">](docs/konfiguracii.md) | [<img src="docs/assets/telegram-promo/09-nodes.png" alt="Узлы VPN" width="400">](docs/uzly.md) | [<img src="docs/assets/telegram-promo/07-routing-cidr.png" alt="Маршрутизация CIDR" width="400">](docs/routing-cidr.md) |
| [<img src="docs/assets/telegram-promo/08-routing-az-warp.png" alt="AZ-WARP" width="400">](docs/warper.md) | [<img src="docs/assets/telegram-promo/04-monitoring-noc.png" alt="Мониторинг и NOC" width="400">](docs/monitoring.md) | [<img src="docs/assets/telegram-promo/03-telegram-integration.png" alt="Telegram" width="400">](docs/Telegram.md) |
| [<img src="docs/assets/telegram-promo/11-client-portal.png" alt="Клиентский портал" width="400">](docs/podpiska.md) | [<img src="docs/assets/telegram-promo/12-unlock-keys.png" alt="Ключи продления" width="400">](docs/podpiska.md) | |

## ✨ Возможности

Подробное описание каждого пункта — в **[docs/vozmozhnosti.md](docs/vozmozhnosti.md)**.

- 🔌 **VPN-клиенты** — OpenVPN, WG/AWG 1.5, AWG 2.0: создание, QR-коды, блокировка, сроки и лимиты трафика ([инструкция](docs/konfiguracii.md))
- 👥 **Абоненты и клиентский портал** — планы, срок доступа, заявки, ключи продления, постоянные ссылки для клиентов ([инструкция](docs/podpiska.md))
- 🌍 **Несколько серверов** — узлы по HTTP / mTLS / SSH, HA-группы primary + replica, прокси-узлы ([узлы](docs/uzly.md), [HA](docs/NodeSync.md))
- 🧭 **Маршрутизация** — CIDR-списки провайдеров (в том числе готовая база с GitHub), конфиг AntiZapret, AZ-WARP, OpenVPN/DNS-настройки ([маршрутизация](docs/routing-cidr.md))
- 📊 **Мониторинг** — NOC, трафик по клиентам, ресурсы сервера, локальная GeoIP ([инструкция](docs/monitoring.md))
- 🔐 **Безопасность** — роли, 2FA и passkey, белый список IP, зашифрованные бэкапы, центр уведомлений ([безопасность](docs/nastrojki/bezopasnost.md))
- 💬 **Telegram** — вход в панель, бот, Mini App с чатом, уведомления и сводки ([инструкция](docs/Telegram.md))

## 🚀 Быстрый старт

**Требования:** Ubuntu 24.04–26.04 или Debian 13 (как у AntiZapret-VPN), root / sudo, доступ в интернет. Для VPS с VPN — 1–2 ГБ RAM; только панель — 1 ГБ + swap.
После полного `apt upgrade` (новое ядро) сначала **перезагрузите сервер**, затем запускайте `install.sh` — установщик сам предупредит, если reboot ещё не сделан.
AntiZapret ставится **отдельно** на VPN-сервер — см. [AntiZapret-VPN](https://github.com/GubernievS/AntiZapret-VPN).

**Python:** установщик сам выбирает runtime через `scripts/python-runtime.sh` — на **Ubuntu 24.04** это **3.12**, на **Ubuntu 26.04** — **3.14**, на **Debian 13** — **3.13**.

**Node.js:** нужен **22+**, только если интерфейс придётся собирать на сервере. Обычно обновление ставит готовую сборку с GitHub, и Node не требуется.

### Порты

После `install.sh` панель сразу доступна по **HTTP** (`http://IP:порт/`, обычно **8000**). HTTPS и Nginx настраиваются позже в UI.

| Порт | Назначение | Куда открывать |
| --- | --- | --- |
| **8000** (или выбранный) | Панель | LAN / интернет — пока панель на этом порту |
| **9100** | Node agent | localhost или между панелью и VPN-узлом (при **SSH-транспорте** агент может слушать только `127.0.0.1`) |
| **22** (типично) | SSH к VPN-узлу | только если включён модуль **Связь с узлами по SSH** |
| **80** / **443** | HTTP ACME / HTTPS | после публикации в **Настройки → Адрес сайта и HTTPS** |

Порты **OpenVPN / WireGuard / AmneziaWG** задаёт **AntiZapret**, не панель.
Откройте порт панели у хостера или вручную (`ufw` / security group). Подробнее: [SECURITY.md](SECURITY.md).

### Варианты установки

Первый вопрос мастера — **что ставим на этот сервер**:

| Вариант | Что ставится | Когда выбирать |
| --- | --- | --- |
| **Только панель** | Веб-интерфейс управления | Отдельный **управляющий сервер**; к нему потом подключаются VPN-узлы (AntiZapret на других машинах) |
| **Панель + узел** | Панель и **локальный узел** на одном хосте | **AntiZapret уже установлен** на этом же сервере (`/root/antizapret`) — типичный случай «всё на одном VDS» |
| **Узел** | Только **node agent** (без панели) | Отдельный **VPN-сервер**, который нужно **подключить к уже работающей панели** на другом хосте |
| **Прокси** | Только **proxy_agent** (без панели и без `proxy.sh`) | Отдельный **RU VPS**, где вы **уже** поставили AntiZapret `proxy.sh`; агент — мониторинг и смена DESTINATION из панели ([прокси](docs/proxy-nodes.md), [установка агента](docs/proxy-agent.md)) |

### Установка

Один скрипт — `install.sh`:

```bash
sudo apt update && sudo apt install -y git wget curl
wget -qO /tmp/install.sh https://raw.githubusercontent.com/Kirito0098/AdminPanelAZ/refs/heads/main/install.sh
sudo bash /tmp/install.sh
```

Мастер задаёт 5 шагов: что ставим, порт панели, сценарий (**Домашняя** по умолчанию или **Коммерческая**), сервисы (модуль Telegram, авто-бэкап) и логин/пароль администратора. Каталог бэкапов — `/var/backups/adminpanelaz`, меняется в панели. Ключ node agent спрашивается только для узла или прокси.

На **RU-прокси** (репозиторий уже на машине, `proxy.sh` установлен вручную):

```bash
cd /opt/AdminPanelAZ
sudo ./install.sh --proxy-only --with-systemd -y
```

Подробнее: [docs/proxy-agent.md](docs/proxy-agent.md) · полная схема: [docs/proxy-nodes.md](docs/proxy-nodes.md).

### После установки

<p align="center">
  <img src="docs/assets/telegram-promo/06-quick-install.png" alt="Быстрая установка AdminPanel AntiZapret" width="900">
</p>

1. Откройте URL из вывода установщика (`http://IP:порт/`)
2. Войдите с логином и паролем из итоговой сводки установщика (блок «Учётные данные») — см. [вход после установки](#вход-после-установки)
3. **Смените пароль** и включите **2FA** — [Настройки → Мой профиль](docs/nastrojki/profil.md)
4. **Переключите панель на HTTPS** — **Настройки → Адрес сайта и HTTPS** (домен или DDNS + Let's Encrypt). HTTP удобен для первого входа, но для постоянной работы HTTPS надёжнее и безопаснее — [инструкция](docs/nastrojki/set-i-publikaciya.md)
5. Если VPN на другом сервере — добавьте узел (HTTP / mTLS / SSH) — [Узлы](docs/uzly.md) · [SSH-транспорт](docs/node-ssh-transport.md)
6. В разделе **Клиенты** нажмите **Синхронизировать** — [инструкция](docs/konfiguracii.md)
7. **Абоненты → Портал и коды** — ключи продления и **клиентский портал** (поддомен + «Настроить под текущую публикацию»)
8. **Telegram** — раздел уже в меню; укажите bot token в UI — [инструкция](docs/Telegram.md)
9. Для **HA** (два сервера на один домен): создайте группу синхронизации на **Узлах**, нажмите **Синхронизировать** (домен → полная синхронизация → verify) — [Node Sync](docs/NodeSync.md). После обновления панели обновите **node agent** на VPN-узлах (**Узлы** → «Обновить», агент перезапустится сам), чтобы в «Узлах» отображалась версия **1.18.4**

> [!NOTE]
> **Авто-бэкап** после install включён (каждые **7** дней) — изменить в [Настройки → Резервные копии](docs/nastrojki/rezervnye-kopii.md).

### Вход после установки

Пароля `admin` / `admin` по умолчанию **нет**. Логин и пароль — в итоговой сводке `install.sh`, блок **«Учётные данные»**.

- Если на шаге **«Администратор»** нажали Enter (или запустили мастер с `-y` без `WIZ_ADMIN_PASSWORD`), генерируется случайный пароль из 16 символов. Он показывается сразу на этом шаге и ещё раз в конце установки — **запишите его**.
- Мастер не принимает пароль короче 8 символов, без букв или без цифр и совпадающий с логином. Слабый `WIZ_ADMIN_PASSWORD` при `-y` заменяется случайным с предупреждением.
- По умолчанию при первом входе панель требует сменить пароль. До первой смены пароль хранится в `backend/.env` (права `600`) как `DEFAULT_ADMIN_PASSWORD`, после смены остаётся только в БД.
- Забыли пароль или потеряли 2FA: `sudo ./scripts/reset-password.py` (или `sudo adminpanelaz` → **7 Сброс пароля / 2FA**); `sudo ./scripts/reset-password.py -u admin --disable-2fa` задаёт случайный пароль и отключает 2FA и passkey.

### 🔄 Обновление

- **Из панели:** **Настройки → Обновление панели** → «Применить обновление» (панель перезапустится сама) — [инструкция](docs/nastrojki/obnovleniya.md)
- **С сервера:** `sudo adminpanelaz` → **1 Обновить и перезапустить**, или `sudo adminpanelaz --update` и затем `--restart`
- **Полное обновление (код + конфигурация сервера):** `sudo ./install.sh --update` или пункт **9** меню — [подробнее](docs/nastrojki/obnovleniya.md#полное-обновление-код--конфигурация-сервера)

Обновление ставит готовый интерфейс с GitHub и проверяет RAM+swap до изменений; детали, команды и версии node agent — в [docs/vozmozhnosti.md](docs/vozmozhnosti.md#обновление-что-происходит-под-капотом).

> [!IMPORTANT]
> **С 2.25.1 на 2.26.0** нужны дополнительные шаги: `--update` из меню дважды, Node.js 22+, node agent 1.11.0, смена ключей агентов, перегенерация nginx и др. — [Обновление с 2.25.1 до 2.26.0](docs/nastrojki/obnovleniya.md#обновление-с-2251-до-2260).

### 🗑️ Удаление и переустановка

```bash
sudo ./install.sh              # меню: переустановка или удаление
sudo ./install.sh --reinstall  # поставить заново, настройки можно оставить
sudo ./install.sh --uninstall  # удалить сервисы панели
```

Если панель уже стоит, «Новая установка» не сбрасывает её молча: предложит обновить, поставить поверх с прежними настройками или настроить с нуля. С `-y` и `--non-interactive` настройки сохраняются, сброс — только с `--force`. Копия файлов настроек остаётся в `.reinstall-backup/`.

`--reinstall` ставит те же роли, что были: панель, агент узла, прокси-агент. Пакеты и интерфейс загружаются до удаления сервисов, поэтому без сети прежняя панель продолжит работать. Если установка или переустановка оборвалась, запустите `sudo ./install.sh` ещё раз: он предложит продолжить.

AntiZapret и VPN-конфиги при удалении панели **не трогаются**. Сайты nginx панели и портала удаляются, чужие остаются.

## 📖 Документация

- **Руководства по разделам панели** — [docs/README.md](docs/README.md)
- **Все возможности подробно, эксплуатация, команды, версии node agent** — [docs/vozmozhnosti.md](docs/vozmozhnosti.md)
- **Адрес сайта, DDNS, HTTPS, StatusOpenVPN на одном домене** — [docs/nastrojki/set-i-publikaciya.md](docs/nastrojki/set-i-publikaciya.md)
- **Безопасность** — [SECURITY.md](SECURITY.md)
- **Node agent** — **1.18.4**; какая возможность с какой версии агента работает — [docs/vozmozhnosti.md](docs/vozmozhnosti.md#версии-node-agent)

## 📝 История изменений

<p align="center">
  <img src="docs/assets/telegram-promo/05-whats-new.png" alt="Последние обновления AdminPanel AntiZapret" width="900">
</p>

**Текущая версия: панель 2.28.0 · node agent 1.18.4** (2026-12-28)

> **В 2.28.0:** обновление сначала делает копию и ставит зависимости, а после сбоя показывает команду возврата; срок абонента больше не сбрасывается; блокировка сразу разрывает OpenVPN; лимит маршрутов делят только включённые провайдеры; копия хранит связь с узлами; HA не трогает реплику до первой синхронизации; node agent 1.18.4 — [CHANGELOG 2.28.0](CHANGELOG.md#2280---2026-12-28) · после обновления панели обновите node agent на узлах

> **В 2.27.3:** установщик не сбрасывает настройки работающей панели; блокировки WireGuard и AWG 2.0 не теряются; HA показывает, какая настройка не дошла до реплики; зависший узел не тормозит мониторинг и бота; продлённый сертификат работает сразу; база сама освобождает место; node agent 1.18.3 — [CHANGELOG 2.27.3](CHANGELOG.md#2273---2026-12-27) · после обновления панели обновите node agent на узлах

> **В 2.27.2:** аудит безопасности (вход, 2FA, сессии, узлы, HA, порталы, бэкапы, обновления); готовая CIDR-база с GitHub; предпроверка обновления (готовая сборка интерфейса и RAM); обновление маршрутов AWG 2.0 без пересоздания профилей; светлая тема по WCAG AA, мобильные тап-цели 44×44 и подтверждения опасных действий; усиленный CI; node agent 1.18.2 — [CHANGELOG 2.27.2](CHANGELOG.md#2272---2026-12-18) · после обновления выполните `sudo ./scripts/nginx-repair.sh`

Полный список: **[CHANGELOG.md](CHANGELOG.md)**

## 💬 Обратная связь

Пожелания, баги и идеи — на доске **[AdminPanelAZ на Fider](https://claymore0098.fider.io/)**.

Перед новой записью **поищите похожие** — если тема уже есть, проголосуйте за неё, а не создавайте дубликат. GitHub не нужен.

## 💖 Поддержка проекта

- Донат: [cloudtips.ru](https://pay.cloudtips.ru/p/3c6704ca)
- Приватная группа Telegram: [Приватная группа в Telegram](https://t.me/+XJwXHTmMvUk3NTli)
- Личные сообщения: [Личные сообщения](https://t.me/Claymore0098)

---

*Сделано с ❤️ для сообщества AntiZapret · [⭐ Star на GitHub](https://github.com/Kirito0098/AdminPanelAZ)*
