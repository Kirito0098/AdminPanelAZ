import type { SettingsSection } from '@/components/settings/SettingsNav'
import type { UserRole } from '@/types'
import { DOCS } from '@/lib/docsUrls'

interface SectionMeta {
  title: string
  description: string
  hint?: string
  /** When changes take effect on this screen (X12): auto-save vs explicit button. */
  saveModeHint: string
  /** GitHub docs guide for this settings section. */
  docsHref?: string
}

export const SECTION_META: Record<SettingsSection, SectionMeta> = {
  personal: {
    title: 'Мой профиль',
    description: 'Внешний вид, пароль и дополнительная защита при входе',
    hint: 'Здесь настраивается только ваш личный аккаунт — остальные разделы видны администраторам.',
    saveModeHint: 'Тема и часовой пояс применяются сразу; пароль — по кнопке «Сохранить пароль»',
    docsHref: DOCS.profile,
  },
  users: {
    title: 'Пользователи панели',
    description: 'Кто входит в панель, с какой ролью и что ему разрешено',
    hint: 'Это доступ в саму панель, а не абоненты VPN: логин, роль администратора и вход.',
    saveModeHint: 'Создание и удаление учётных записей выполняются сразу',
    docsHref: DOCS.users,
  },
  security: {
    title: 'Защита входа',
    description: 'Ограничение доступа по IP и блокировка подозрительных подключений',
    hint: 'Полезно, если панель доступна из интернета: можно разрешить вход только с ваших адресов.',
    saveModeHint: 'Переключатели доступа и блокировки сохраняются сразу; адреса, лимиты и «Интеграции» — по кнопке «Сохранить»',
    docsHref: DOCS.security,
  },
  config_delivery: {
    title: 'Выдача VPN-профилей',
    description: 'Скачивание файлов маршрутов',
    hint: 'Публичная ссылка открывает файлы всем, у кого она есть, — включайте осознанно.',
    saveModeHint: 'Переключатель сохраняется сразу; ссылки на приложения — по кнопке «Сохранить»',
    docsHref: DOCS.configDelivery,
  },
  maintenance: {
    title: 'Обслуживание VPN',
    description: 'Обновление профилей клиентов, очистка старых данных и перезапуск служб',
    hint: 'Операции в этом разделе могут временно прервать VPN-подключения. Лучше выполнять в спокойное время.',
    saveModeHint: 'Действия выполняются сразу после подтверждения; сроки хранения — по кнопке «Сохранить сроки»',
    docsHref: DOCS.maintenance,
  },
  backup: {
    title: 'Резервные копии',
    description: 'Сохранение и восстановление настроек панели',
    hint: 'Перед крупными изменениями рекомендуется сделать копию — так проще откатиться при ошибке.',
    saveModeHint: 'Восстановление и действия выполняются сразу после подтверждения; настройки — по кнопке «Сохранить настройки»',
    docsHref: DOCS.backup,
  },
  panel_notify: {
    title: 'Уведомления в панели',
    description: 'Колокольчик: какие события и какому админу показывать',
    hint: 'Настраивает только колокольчик и ленту в панели. Сообщения бота — на странице Telegram, вкладка «Уведомления».',
    saveModeHint: 'Переключатели сохраняются сразу',
    docsHref: DOCS.monitoringAlerts,
  },
  monitoring: {
    title: 'Нагрузка и уведомления',
    description: 'Когда предупреждать о высокой нагрузке и куда отправлять сообщения',
    hint: 'Можно получать оповещения в Telegram, если на сервере заканчивается память или процессор перегружен.',
    saveModeHint: 'Пороги — по кнопке «Сохранить»; правила — сразу при переключении',
    docsHref: DOCS.monitoringAlerts,
  },
  vpn_network: {
    title: 'Адрес сайта и HTTPS',
    description: 'Как панель открывается в браузере: домен, HTTPS и Cloudflare',
    hint: 'Настройте, если панель должна открываться по вашему домену с замочком HTTPS. Cloudflare — отдельная вкладка внутри раздела.',
    saveModeHint: 'Изменения применяются кнопкой раздела — «Применить настройки» или «Сохранить»',
    docsHref: DOCS.publish,
  },
  modules: {
    title: 'Разделы панели',
    description: 'Какие функции включены и сколько ресурсов они потребляют',
    hint: 'Можно отключить ненужные разделы или выбрать сценарий «Домашнее» на слабом сервере.',
    saveModeHint: 'Переключатели — по кнопке «Сохранить изменения»; сценарии — сразу после подтверждения',
    docsHref: DOCS.modules,
  },
  updates: {
    title: 'Обновление панели',
    description: 'Проверка и установка новых версий',
    hint: 'Перед обновлением сделайте резервную копию. Процесс может занять до 15–20 минут — не прерывайте его.',
    saveModeHint: 'Обновление запускается сразу после подтверждения',
    docsHref: DOCS.updates,
  },
  panel_ops: {
    title: 'Перезапуск и пересборка',
    description: 'Сборка интерфейса и перезапуск сервиса adminpanelaz',
    hint: 'Сборка интерфейса может занять продолжительное время на слабом сервере. Дождитесь завершения, не запускайте повторно.',
    saveModeHint: 'Пересборка и перезапуск запускаются сразу после подтверждения',
    docsHref: DOCS.panelOps,
  },
  tests: {
    title: 'Проверка работы',
    description: 'Автоматическая диагностика: всё ли запущено и открывается ли сайт',
    hint: 'Если что-то не работает — запустите проверку, она подскажет, где искать проблему.',
    saveModeHint: 'Проверка запускается сразу',
    docsHref: DOCS.diagnostics,
  },
  support: {
    title: 'Поддержка проекта',
    description: 'Обратная связь, донат, Telegram и звезда на GitHub',
    hint: 'AdminPanelAZ — свободный проект. Отзывы, поддержка и звезда на GitHub помогают ему развиваться.',
    saveModeHint: 'Здесь нечего сохранять — только ссылки',
  },
}

export function getSectionMeta(section: SettingsSection): SectionMeta {
  return SECTION_META[section]
}

export const ROLE_LABELS: Record<UserRole, string> = {
  admin: 'Администратор',
  user: 'Пользователь',
}

export const ROLE_HINTS: Record<UserRole, string> = {
  admin: 'Полный доступ ко всем настройкам и VPN',
  user: 'Доступ к панели с ограниченными правами.',
}

const VPN_SERVICE_LABELS: Record<string, string> = {
  'openvpn-server@antizapret-udp': 'OpenVPN AntiZapret (UDP)',
  'openvpn-server@antizapret-tcp': 'OpenVPN AntiZapret (TCP)',
  'openvpn-server@vpn-udp': 'OpenVPN VPN (UDP)',
  'openvpn-server@vpn-tcp': 'OpenVPN VPN (TCP)',
  'wg-quick@antizapret': 'WireGuard AntiZapret',
  'wg-quick@vpn': 'WireGuard VPN',
}

export function getVpnServiceLabel(service: string): string {
  return VPN_SERVICE_LABELS[service] ?? service
}
