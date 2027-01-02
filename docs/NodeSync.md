# Node Sync / HA (AntiZapret failover)

## Сценарий

Один или два домена (`ovpn.example.com` / `awg.example.com`), A-записи на primary IP + replica IP. Клиент переключается между IP только если PKI (`/etc/openvpn/easyrsa3`), WireGuard peers и клиенты совпадают на обоих серверах.

## MVP (этап 5.1–5.3)

- **Sync Group** — primary + 1+ replica, shared domains (`shared_domain` → `OPENVPN_HOST`, `shared_domain_wireguard` → `WIREGUARD_HOST`; пустой WG-домен = тот же, что OpenVPN). Домен — имя хоста или IPv4 без схемы, порта и пути: `https://ovpn.example.com/`, `ovpn.example.com:443`, `ovpn.example.com/path` отклоняются с понятной ошибкой ещё в форме, до запроса к узлам. Уже сохранённое «грязное» значение остаётся редактируемым, чтобы легаси-группу можно было переименовать. В группу входят **только VPN-узлы**: прокси-узел (`node_kind=proxy`) в primary или replica отклоняется с ошибкой 400 «В HA-группу можно включать только VPN-узлы». Старые группы с прокси-узлом не меняются автоматически — в списке групп появляется предупреждение, и узел нужно убрать из группы вручную.
- **Полная синхронизация** (кнопка **Синхронизировать**, в журналах и ниже — push full) — `client.sh 8` на primary → transfer → **HA restore** на replica (`?ha_replica=true`): **wipe-and-replace** VPN/crypto (PKI `easyrsa3`, server WireGuard `.conf`, каталоги профилей OVPN/WG/AWG) — **без `client.sh 7`**. Каталог `config/` — **merge** (как раньше). Дополнительно копирует непустые `OPENVPN_HOST` / `WIREGUARD_HOST` из `setup` primary на каждую replica **перед** restore. После restore — **байт-копия `.ovpn`** с primary, **prune** VPN-клиентов only-on-replica, restart OpenVPN + apply WireGuard runtime. Если на primary установлен слой AZ-AWG2 — overlay копируется на replica (`sync_amneziawg2_state_from_primary`). Ошибки copy/prune/restart/AWG2 → `sync_status=failed` (не warning).
- **Блокировки WG/AWG 1.5 / AWG 2.0 на replica** — `wg syncconf` из конфигов primary возвращает peer'ов, убранных из runtime блокировкой. Поэтому после копирования политик доступа в Push full и после каждой HA crypto sync (create/delete/renew, heal) панель заново блокирует на replica всех заблокированных по её политикам клиентов: node agent 1.11.0 — пакетно (`…/runtime/block-batch`), старый агент — по одному клиенту. Если синхронизация упала после применения состояния primary, блокировки всё равно возвращаются, а исходная ошибка сообщается. Сбой блокировки одного клиента не останавливает остальных; синхронизация помечается неуспешной с именами клиентов.
- **Verify** — списки OVPN/WG клиентов + checksums PKI/WG/config/**`.ovpn`** + **read-only проверка сертификатов в `.ovpn`** (профили проверяет узел: на агенте ≥ 1.18.1 — одним запросом)

### До первой синхронизации

Пока новую группу (или группу с новой репликой либо новым основным узлом) ни разу не синхронизировали целиком, панель **ничего** не отправляет на реплики: ни клиентов, ни настройки, ни домен. В списке групп стоит «Сначала синхронизируйте», а **Домен** недоступен. Иначе обычное создание клиента стёрло бы на запасном сервере его собственные ключи.

- Перед первой полной синхронизацией панель сохраняет копию каждой реплики на своём сервере: `<каталог бэкапов>/ha-replica-copies/node-<номер>-<время>/`. Не удалось сохранить: синхронизация останавливается, реплика не изменена. Эти копии панель сама не удаляет.
- Если синхронизацию оборвал перезапуск панели, группа получает состояние «ошибка», а не остаётся навсегда в «Репликация…».
- При смене основного узла владельцы, сроки, теги и ссылки портала переходят на записи нового основного узла.
- **Расформирование группы** ничего не удаляет на серверах. Клиенты реплики остаются рабочими, но блокировки и сроки основного узла на них больше не переносятся. Окно подтверждения об этом напоминает.

### OpenVPN-профили и HA

- Один `.ovpn` и один сертификат должны работать на **обоих** IP за общим доменом. HA копирует **PKI** (`easyrsa3`, включая `crl.pem`) и **байт-идентичные файлы `.ovpn`** с primary на replica — без перевыпуска сертификатов.
- **Push full** и **HA crypto sync** не вызывают `client.sh 1`. На replica при Push full / crypto sync **не** выполняется `client.sh 7` — только wipe + import PKI + copy `.ovpn` с primary. **HA crypto sync** перед import `easyrsa3` делает `rmtree` каталога PKI; WireGuard server `.conf` — mirror-sync (лишние `.conf` на replica удаляются).
- **Create** и **renew** на primary: `client.sh 1` (+ точечный patch remote hosts, без `client.sh 7`); HA crypto — фон `ha_client_sync` с локом на группу.
- **Download / Telegram** читают `.ovpn` с диска без repair; при выдаче панель может подставить multi-remote из списка узла в БД (диск и HA-копия остаются стоковыми). Список remote **не** реплицируется Push full — задаётся на каждом узле отдельно ([antizapret-config.md](antizapret-config.md#несколько-адресов-подключения)).
- **Verify** сравнивает fingerprint `openvpn/client_profiles` и блок `openvpn_profile_certs` (read-only). При расхождении — **Push full**, не автоматический renew.
- **Проверка сертификатов в профилях идёт на узле.** Начиная с node agent **1.18.1** панель получает серийники и сроки всех `.ovpn` одним запросом `POST /openvpn/certs/status`; содержимое профилей по сети не перечитывается, поэтому Verify и изменение клиента на сотнях профилей больше не упираются в сотни запросов к агенту. На агенте 1.18.0 и старше используется прежний путь (список профилей пачками, затем поштучное чтение) — результаты те же, только дороже. Сам блок `openvpn_profile_certs` и правило «при расхождении — Push full» не менялись.
- **Verify** сравнивает и то, что реплика реально запустила: peer WireGuard на интерфейсах `antizapret`/`vpn` (`wg show`, расхождение `wireguard_peers`) и клиентов AZ-AWG2, если он установлен на primary (`awg2_clients`).
- **Verify** в режиме `auto` сравнивает и настройки AntiZapret (`setup`): расхождение `antizapret_settings` с перечнем ключей. Ключ, которого не знает старый агент, расхождением не считается. В `manual_full` настройки намеренно не сравниваются: панель их не копирует.
- **Изменения DNS-серверов и OpenVPN** (MTU, DCO, протоколы, патч, профили и логи), которые реплика не приняла, панель запоминает. Verify показывает их как `replica_change` с причиной, и группа не считается готовой, пока реплика изменение не примет.
- **Разные версии DNS на узлах.** Номер 6 может означать Comss на старом узле и GeoHide на новом. Панель сопоставляет наборы по названию и учитывает переход GeoHide между номерами 7 и 6. Если подходящего набора нет или в старом задании остался только неоднозначный номер, запись на реплику не выполняется. Проверьте доступные наборы, заново выберите совместимый на основном узле и повторите сверку.
- **Verify** сравнивает адреса подключения на узлах с доменом группы (расхождение `group_domain`) и блокировки клиентов (`client_policies`). В `auto` разные блокировки считаются расхождением, в `manual_full` это предупреждение со списком клиентов: панель их в этом режиме не переносит.
- Кнопка **Повторить** в отчёте проверки снова отправляет на реплики недошедшие настройки и запускает проверку. Полная синхронизация для этого не нужна.

### AWG 2.0 HA crypto-sync

- Для AZ-AWG2 в HA используется crypto-sync через byte-copy, а не `awg-client add` на replica.
- Архивируются пути `/etc/amnezia/amneziawg` и `/opt/antizapret-awg/clients`; из архива исключаются `stats.db`, `venv/` и `__pycache__/`. Локальный `stats.db` на узле остаётся для мониторинга и в HA не копируется.
- Если на replica нет слоя `az-awg2`, синхронизация завершается ошибкой и панель показывает `install_command`. Криптоархив больше 256 МБ отклоняется с ошибкой 502 «Архив криптосостояния … превышает допустимый размер (256 МБ)».
- После restore на replica выполняется `apply_runtime`, чтобы применить состояние узла. Если `apply_runtime` не прошёл, файлы на реплике уже новые, а группа получает `sync_status=drift` («есть расхождения») и уведомление админу.

## API

| Method | Route |
|--------|-------|
| GET/POST | `/api/nodes/sync-groups` |
| GET/PUT/DELETE | `/api/nodes/sync-groups/{id}` |
| POST | `/api/nodes/sync-groups/{id}/setup` |
| POST | `/api/nodes/sync-groups/{id}/apply-shared-domain` |
| POST | `/api/nodes/sync-groups/{id}/verify` |
| POST | `/api/nodes/sync-groups/{id}/retry-settings` |
| GET | `/api/nodes/sync-groups/{id}/status` |

Node agent **≥ 1.5.0** (для byte-copy `.ovpn` и HA restore): `POST /backups/antizapret/restore?ha_replica=true`, `GET /backups/antizapret/download`, `GET /backups/antizapret/fingerprints`, `GET/POST /profiles/openvpn/export|import`, `GET /openvpn/easyrsa3/index`, `GET /wireguard/server-config-files`, `DELETE /wireguard/server-config-file/{filename}`. Пакетная переблокировка WG/AWG 1.5 / AWG 2.0, файлы WARP/RPZ/Lua и запись режимов WARP 3/4 и `WARP_MTU` на replica требуют node agent **1.11.0**. `POST /openvpn/certs/status` и `POST /profiles/openvpn/patch-remote-hosts` появились в node agent **1.18.1**; без них панель делает то же самое поштучно. Обновление агента: [uzly.md](uzly.md#обновление-агента-на-узле).

## Ограничения

- **HA-контекст для не-админа.** `GET /api/nodes/active` возвращает пользователю только роль узла в HA, статус и режим синхронизации; домены, имя группы, id и имя primary, id группы и отпечаток SSH-хоста скрыты. Администратор видит ответ полностью.
- **Лимит криптоархива.** При HA-синхронизации архивы больше 256 МБ не передаются (502). `GET /api/nodes/active` для не-админа также не раскрывает отпечаток SSH-ключа (`ssh_host_key_fingerprint`).
- DNS панель не настраивает — второй IP добавляется у регистратора вручную **после Verify ready=true**
- Оба сервера должны быть установлены одинаковым `setup.sh`
- Push full **destructive** на replica для **VPN/crypto** (wipe-and-replace, не merge). `config/` остаётся merge; `warper-include-ips.txt` — node-local (excluded из fingerprint parity)
- Удаление HA-группы **не** очищает диск replica — для выравнивания выполните Push full
- Split-brain: изменения только на primary; при failed sync — `sync_status=failed`, Push full или (в `auto`, opt-in) incremental auto-heal
- **`manual_full`** (по умолчанию) — полное выравнивание через **Push full**; клиенты на replica попадают в панель после Push full (импорт в БД + политики + снимок трафика). HA-бейдж на primary — **да** (`sync_group_id`, без теней на replica). **Create / delete / renew OVPN на primary** дополнительно копируют **crypto-состояние** (WG conf + профили, easyrsa3) на replica — один профиль работает на обоих IP; shadow `VpnConfig` и прочая auto-репликация политик/файлов — **нет**. После расформирования группы на replica: **Клиенты → Синхронизировать**
- **Обратное переключение `auto` → `manual_full`** снимает у теневых строк реплик и `ha_primary_config_id`, и `sync_group_id` (реплики перестают быть частью группы); у конфигов primary `sync_group_id` остаётся — HA-бейдж сохраняется. Изменения DNS и OpenVPN, которые реплика ещё не приняла, забываются: после возврата в `auto` сохраните их ещё раз
- **`LOCAL_ANTIZAPRET_ENABLED=false` и локальный узел в HA-группе** — локальный узел **не** удаляется (иначе у группы остался бы висящий участник): панель пишет предупреждение в лог, а в списке групп показывает «Локальный узел состоит в HA-группе «X» — сначала расформируйте группу». Автоматического расформирования нет; сначала удалите группу, затем узел исчезнет при следующей синхронизации списка узлов
- **`auto`** — см. раздел [v2 — HA auto-sync](#v2--ha-auto-sync-этапы-ac) ниже

## v2 — HA auto-sync (этапы A–C)

### Режимы `sync_mode`

| Режим | Поведение | Когда использовать |
|-------|-----------|-------------------|
| **`manual_full`** (по умолчанию) | Авто-репликация политик/файлов **отключена**. Выравнивание — **Push full**. Create/delete/renew клиента на primary **копирует crypto** (WG + OVPN PKI) на replica без shadow `VpnConfig`. | Первая настройка HA, редкие правки, split-brain recovery |
| **`auto`** | Изменения на **primary** автоматически реплицируются на все **online** replica группы. Primary — источник истины; на replica — теневые `VpnConfig` (`ha_primary_config_id`) с тем же `client_name`. | Повседневная работа: админ правит только primary |

API принимает ровно два значения — `auto` и `manual_full` (`Literal` в схемах Create/Update; всё остальное, включая `manual`, `Auto`, `AUTO ` и опечатки, — 422). Уже сохранённые значения нормализуются идемпотентной стартовой миграцией: `manual` и варианты написания `manual_full` → `manual_full`, `Auto`/`AUTO` → `auto`, неизвестное значение → `manual_full`.

**Shadow-связи (`ha_primary_config_id`):**

- **Push full** выравнивает ключи и файлы на диске replica; shadow-связи в БД нужны панели для event-driven операций (delete, block, metadata, renew).
- После **Push full**, **HA Setup** или переключения группы на **`auto`** выполняется автоматическое связывание существующих клиентов primary ↔ replica по `(client_name, vpn_type)`.
- Клиенты, созданные через панель уже в режиме `auto`, получают shadow при create.
- Если shadow ещё нет (редкий edge case), **delete** на primary дополнительно копирует crypto-состояние на все replica (fallback, как в `manual_full`).
- Клиенты только на replica без пары на primary удаляются при **Push full** (prune); до этого Verify покажет drift `only_replica`.

**Операционные правила (оба режима):**

- Работайте с HA **только на primary** (на replica create/delete/renew/block, правки defaults, **редактор файлов**, **маршрутизация**, **списки доменов/IP в настройках**, настройки OpenVPN (MTU/DCO/протоколы/патч), **AZ-AWG2 restore и обфускация** и **теги конфигов** отвечают **403**; чтение и SSE-потоки доступны).
- **AZ-WARP и OpenVPN Buffer Guard** настраиваются на каждом сервере отдельно, в том числе на реплике. С основного узла они не копируются.
- Правки по SSH вне панели → drift; устранение: Push full или (в `auto`, opt-in) incremental auto-heal.
- После split-brain, смены primary или состава группы — **Push full**.
- DNS панель не настраивает — второй A-record добавляется у регистратора **после Verify ready=true**.

### Что реплицируется в `sync_mode=auto`

#### VPN-клиенты и политики доступа

| Операция | Replica |
|----------|---------|
| Create / delete client | Копия crypto-состояния primary: `/etc/wireguard/antizapret.conf` и `vpn.conf` (WARP-аккаунты `warp-*.conf` у каждого узла свои и не копируются) + **те же файлы профилей** WG/AWG 1.5 (PrivateKey/PSK) или `/etc/openvpn/easyrsa3/` + **байт-копия `.ovpn`** с primary + restart OpenVPN (OVPN); shadow `VpnConfig` |
| Renew OpenVPN cert | Копия easyrsa3 + `.ovpn` с primary после явного `client.sh 1` на primary; тот же `client_name`, новый срок |
| Temp / permanent block, unblock | Та же политика в БД + runtime (iptables/WG) |
| Set / clear traffic limit | Те же `traffic_limit_*` + reconcile runtime |
| WG set-expiry | Тот же `expires_at` + runtime |
| Срок доступа профиля (`access_until`): правка в карточке, каскад со срока пользователя, продление ключом продления | Тот же `access_until` в политике на replica; сбой на реплике → `sync_status=failed` |
| OpenVPN disconnect | Разрыв сессии на primary и replica (если клиент онлайн). Кулдаун-бан (по умолчанию 15 с, `OPENVPN_DISCONNECT_COOLDOWN_SECONDS`) хранится в строке политики клиента (`openvpn_access_policy.cooldown_until`) и переживает перезапуск панели: срок снимает любой пересчёт политик (тик трафика, проверка доступа), а повторный бан с новым сроком не снимается старым таймером |
| OpenVPN tuning: протоколы (UDP/TCP), патч (сборка из исходников) | То же применение на каждой replica (`sync_mode=auto`); сбой реплики не валит ответ панели — он уходит в `warnings` ответа (primary уже применён) |
| PATCH: description, owner | Обновление shadow `VpnConfig` (метаданные панели) |
| Bulk: block, renew, unblock | Как одиночные операции |
| CSV import / template apply | Create + политики (лимит, block) из CSV или шаблона |
| Node default policy | `PUT …/node-defaults/{primary_id}` → копия на replica (**только primary**, на replica node_id — 403) |

**Consumed traffic (байты)** — **не** синхронизируются; считаются per node. Паритет — лимит, блок и policy row.

> **Наблюдение → Трафик** при этом умеет показывать **суммарный** объём логического клиента по всем узлам группы (UI-агрегация, хранение остаётся per node). Лимит трафика по-прежнему проверяется по каждому узлу отдельно. См. [traffic-monitoring.md](traffic-monitoring.md).

#### Файлы AntiZapret (`/root/antizapret/config/`)

| Операция | Replica |
|----------|---------|
| Списки в «Настройках» (домены/IP) | Те же файлы + фон `config_apply` (`doall.sh` без `client.sh 7` + replicate) |
| Редактор файлов (один / batch) | То же: запись на primary сразу, `doall`/HA — фон `config_apply` |
| AZ-AWG2 restore / obfuscation | Overlay на primary сразу; реплики — фон `ha_awg2_sync` (лок группы) |
| Routing UI (route files: include/exclude/forward/drop IPs) | Те же файлы на replica без `doall.sh` по умолчанию |
| Routing UI (provider files) | Тот же list-файл на реплике; включение/выключение провайдера тоже реплицируется, `AP-*-include-ips.txt` строится на каждой реплике |
| Редактор: файлы WARP и RPZ (`include-warp-hosts.txt`, `exclude-warp-hosts.txt`, `*-rpz.txt`) | Те же файлы + опционально `doall.sh` |
| Редактор: `custom.lua` / `custom2.lua` / `custom3.lua` (`/etc/knot-resolver`) | Тот же файл, перезапуск `kresd@1` / `kresd@2` / `kresd@3` на replica без `doall.sh`; если резолвер не поднялся — прежний файл возвращается, группа → `failed` с текстом отката (агент **1.18.1**; на 1.18.0 и старше такой отказ неотличим от «файл не поддерживается» и при auto-heal пропускается) |
| **DNS: ответ на AAAA** | Помеченный блок в `custom.lua` / `custom2.lua` — как при правке Lua |

Файлы WARP, RPZ и Lua поддерживаются с node agent **1.11.0**. При правке на primary реплика со старым агентом получает ошибку («Обновите node agent панели на узле…», группа → `failed`). Фоновое auto-heal такие файлы на старом агенте пропускает, не помечая реплику ошибкой — но только когда агент не знает самого имени файла. Если агент файл знает, а применить не смог (`kresd` не поднялся с новым Lua и файл откачен), с node agent **1.18.1** это настоящая ошибка: группа → `failed`, русский текст отката — в `last_sync_error`. До 1.18.1 такой отказ агента неотличим от «файл не поддерживается» и по-прежнему пропускается.

См. [edit-files.md](edit-files.md) — auto vs ручной перенос.

#### Конфигурация AntiZapret (`setup`)

| Операция | Replica |
|----------|---------|
| `PUT /routing/antizapret-settings` | Те же ключи `setup` (см. исключения ниже) |
| `POST /routing/apply` | Фоновый apply (`doall.sh ips`) на каждой replica — **только** при `sync_mode=auto` и наличии группы; профили на реплике не пересоздаются |

Режимы встроенного WARP None / All уходят на replica как `n` / `y` — их понимает и старый (до 1.11.0) node agent. Режимы Domain / Custom (`ANTIZAPRET_WARP` 3 / 4) и `WARP_MTU` старый агент записать не может: после записи панель перечитывает setup реплики и при расхождении помечает синхронизацию ошибкой (`sync_status=failed`, «Обновите node agent панели на узле и сохраните ещё раз»), а не оставляет реплику молча без WARP.

См. [antizapret-config.md](antizapret-config.md).

#### CIDR / providers

| Операция | Replica |
|----------|---------|
| Ручное редактирование provider file | Тот же **list-файл** (`*-ips.txt`) на реплике; `AP-*-include-ips.txt` создаётся только когда провайдер включён на узле |
| Toggle провайдера (`POST /routing/providers/{filename}/enabled`) | Тот же флаг на всех репликах (`replicate_provider_enabled`): `AP-*-include-ips.txt` появляется или удаляется на каждой реплике |
| `POST /routing/sync` (compile) | Deploy скомпилированных list-файлов на replica группы; apply на репликах — отдельными задачами |

Панель реплицирует только свои `AP-*-include-ips.txt` и list-файлы провайдеров; встроенные списки AntiZapret (`download/*ips.txt`) на репликах обновляет сам AntiZapret-VPN.

### Исключения (не копировать / не перезаписывать)

| Область | Исключение | Где задано |
|---------|------------|------------|
| Config files | `warper-include-ips.txt` и др. node-local файлы | `CONFIG_FINGERPRINT_EXCLUDE` в `fingerprints.py` |
| Setup (`/root/antizapret/setup`) | (пусто) — все ключи из `ANTIZAPRET_PARAMS`, включая `ANTIZAPRET_WARP` / `VPN_WARP` | `ANTIZAPRET_PARAMS` |
| Setup | **`OPENVPN_HOST` / `WIREGUARD_HOST` реплицируются** (из `shared_domain` / `shared_domain_wireguard`) | — |
| Verify / Push full | Excluded config не ломают паритет fingerprint `antizapret/config` | `fingerprints.py` |

### Apply shared domain (`POST …/apply-shared-domain`)

Записывает домены группы в setup на **primary и всех replica**:
- `shared_domain` → `OPENVPN_HOST`
- `shared_domain_wireguard` → `WIREGUARD_HOST` (если пусто — тот же host, что `shared_domain`)

Так же, как в оригинальном AntiZapret `setup.sh`, можно задать **разные** домены для OpenVPN и WG/AWG 1.5. Затем на каждом узле: список **Адреса подключения** **заменяется** на `[shared_domain]` (чужие remote от другого HA/прокси сбрасываются — иначе они оставались 2–3-й строкой в `.ovpn`); `doall.sh` + `client.sh 7`. Прокси и запасные remote для этой группы снова задаются вручную в «Адреса подключения». Фоновая задача `node_sync_shared_domain`; ошибка на одном узле не прерывает остальные (partial failure → `sync_status=failed`, детали в `last_sync_error`). Вызывается при **HA Setup** (если при создании включён переключатель «Сразу настроить группу»), при изменении доменов в группе, а также вручную кнопкой «Домен». Создание группы **без** Setup **не** применяет домены автоматически.

### Partial failure

- Primary **не откатывается** при ошибке на одной replica.
- Ошибку и расхождение снимает только проверка без расхождений или полная синхронизация. Успешная операция с другим клиентом их не стирает.
- Массовые операции с клиентами идут одной фоновой задачей на группу: ключи копируются на каждую реплику один раз на протокол, а не для каждого клиента.
- `sync_status=failed`, `last_sync_error` — детали; audit `ha_replicate_partial_failure`.
- `sync_status=drift` — файлы на реплику скопированы, но WireGuard (`wg syncconf`) или AZ-AWG2 (`apply_runtime`) их не применил. В `last_sync_error` — причина, админ получает уведомление `node_sync_drift` (отдельная подписка «HA: расхождение основного узла и реплики», не «Изменение настроек»; один раз при переходе в `drift`). При возврате группы в норму приходит парное уведомление о том, что расхождение устранено. Повторно на каждом цикле проверки уведомление не отправляется. Статус снимается проверкой без расхождений или успешной синхронизацией. Автоповтора нет.
- Пока группа в `pending`, `PUT`/`DELETE /api/nodes/sync-groups/{id}` отвечают `409` «Идёт синхронизация, повторите после её окончания»; репликация клиентов, crypto sync и reconcile worker статус такой группы не меняют.
- Смена primary или набора реплик через `PUT` снимает старые связи клиентов и строит новые по новому составу (как Push full): `auto` — shadow-строки на репликах, `manual_full` — HA-бейдж у клиентов нового primary.
- UI: warning-toast при `sync_status=failed` (polling auto-групп) или при `warnings` в API.
- **Группа не зависает в `pending`.** Если задача настройки группы («Синхронизировать») или применения общего домена упала, группа сразу переходит в `failed` с текстом ошибки. Если задача прервалась перезапуском панели или завершилась без итогового статуса, группу переводит в `failed` старт панели или воркер сверки. Раньше повторная настройка отвечала `409` «синхронизация уже выполняется», а auto-heal группу пропускал.
- **Auto-heal** (opt-in, `NODE_SYNC_AUTO_HEAL=true`): reconcile worker пытается incremental heal (`crypto_sync` / `policy_sync` / `config_sync` / `antizapret_sync`); **никогда** auto Push full. `policy_sync` копирует все строки политик и пересчитывает `banned_clients` одним проходом на реплику, runtime (WG/AWG2) применяет только изменившимся клиентам и пакетно переблокирует заблокированных — без вызова на каждого клиента. После N неудач подряд — notify (один раз) + `failed`, и авто-лечение группы приостанавливается: проверка продолжается, `last_sync_error` сообщает о приостановке. Возобновляется после успешной «Синхронизировать» или проверки без расхождений (счётчик сбрасывается).

### Reconcile worker

- Периодический Verify всех групп (`NODE_SYNC_RECONCILE_*`, default каждые 600 с).
- Drift → `sync_status=failed` + admin notify (по переходу в расхождение и парным восстановлением; в `auto` + auto-heal — notify один раз после N неудачных heal подряд, дальше heal приостановлен до ручной синхронизации или проверки без расхождений).
- Push full остаётся для bootstrap и disaster recovery.

- Пока изменения клиентов или настроек едут на реплики, плановая проверка группы пропускается (но не дольше 30 минут).

### Dashboard HA badge

- Одна карточка клиента (logical primary), badge «HA: domain (N узл.)».
- Список configs при активном узле в группе — primary.
- В `auto` — теневые `VpnConfig` на replica; в `manual_full` — только `sync_group_id` на primary.

### Настройки `NODE_SYNC_*` (`.env`)

| Переменная | Default | Назначение |
|------------|---------|------------|
| `NODE_SYNC_RECONCILE_ENABLED` | `true` | Периодический reconcile worker |
| `NODE_SYNC_RECONCILE_INTERVAL_SECONDS` | `600` | Интервал reconcile |
| `NODE_SYNC_AUTO_REPLICATE_CONFIG_FILES` | `true` | Auto: репликация config files с primary |
| `NODE_SYNC_AUTO_REPLICATE_POLICIES` | `true` | Auto: репликация политик доступа |
| `NODE_SYNC_REPLICATE_DOALL` | `true` | Запускать `doall.sh` на replica после file sync |
| `NODE_SYNC_AUTO_HEAL` | `false` | Opt-in incremental heal после drift |
| `NODE_SYNC_AUTO_HEAL_MAX_FAILURES` | `3` | После N неудачных heal подряд: notify один раз и приостановка авто-лечения до ручной синхронизации или проверки без расхождений |

### Связанные документы

- [edit-files.md](edit-files.md) — редактор файлов, HA auto vs manual transfer
- [antizapret-config.md](antizapret-config.md) — настройки `setup` и их копирование на реплику
