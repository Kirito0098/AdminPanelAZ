import { Link } from 'react-router-dom'
import { BookOpen, ChevronDown, Terminal } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { AWG2_INSTALL_CMD, type Awg2Tab } from './utils'
import type { Awg2HealthResponse } from '@/types'
export default function Awg2Guide({
  health,
  go,
}: {
  health: Awg2HealthResponse | null
  go: (tab: Awg2Tab | 'overview') => void
}) {
  const install = health?.install_command?.trim() || AWG2_INSTALL_CMD
  const update = health?.update_command?.trim() || AWG2_INSTALL_CMD + ' --update'
  const topics = [
    [
      'Как выдать профиль клиенту?',
      'В «Клиентах» откройте AWG 2.0. Выберите профиль AntiZapret для отдельных сетей или полный VPN. Для временного доступа задайте срок при создании. Там же можно заблокировать клиента.',
      '/?protocol=amneziawg2',
      'Клиенты AWG 2.0',
    ],
    [
      'Что делать после обновления списков?',
      'Сравните сети, обновите затронутые профили и передайте их владельцам для повторного импорта.',
      'routes',
      'Сравнить маршруты',
    ],
    [
      'Как работает синхронизация HA?',
      'Установите AWG 2.0 на каждом участнике. Изменения вносите на основном узле. Панель переносит настройки и профили на реплики. Статистика каждого узла остаётся локальной.',
      '/nodes',
      'Инфраструктура',
    ],
    [
      'Где смотреть подключения и трафик?',
      'На обзоре видны последние подключения. Для подробной проверки откройте мониторинг и выберите AWG 2.0.',
      '/monitoring?tab=traffic&protocol=amneziawg2',
      'Трафик',
    ],
    [
      'Почему нельзя изменить профиль?',
      'Пока сервер и клиенты могут получить разные параметры, панель разрешает только просмотр.',
      'obfuscation',
      'Текущий профиль',
    ],
    [
      'Как восстановить настройки?',
      'Откройте копию панели с компонентом AWG 2.0. Отдельный архив предназначен для переноса или хранения.',
      'backup',
      'Резервная копия',
    ],
    [
      'Чем отличаются AWG 2.0 и AZ-WARP?',
      'AWG 2.0 создаёт VPN-профили отдельно от штатного AmneziaWG. AZ-WARP направляет выбранный трафик через Cloudflare и настраивается на каждом узле отдельно.',
      '/protocols/warper',
      'AZ-WARP',
    ],
  ]
  return (
    <div className="aw-panels">
      <div className="aw-nets aw-guide">
        <section className="aw-box">
          <header>
            <h2>
              <BookOpen />
              Частые вопросы
            </h2>
          </header>
          {topics.map(([title, body, target, label], i) => (
            <details key={title} open={i === 0}>
              <summary>
                {title}
                <ChevronDown />
              </summary>
              <p>{body}</p>
              {target.startsWith('/') ? (
                <Link to={target}>{label} ↗</Link>
              ) : (
                <button onClick={() => go(target as Awg2Tab)}>{label} →</button>
              )}
            </details>
          ))}
        </section>
        <section className="aw-box">
          <header>
            <h2>
              <Terminal />
              Установка и обновление
            </h2>
          </header>
          <p>
            Базовую установку AntiZapret и перезагрузку узла выполняют через SSH. Для AWG 2.0 в панели есть отдельный
            мастер.
          </p>
          <Button variant="outline" size="sm" onClick={() => go('overview')}>
            Проверить состояние узла
          </Button>
          <details>
            <summary>
              Команды проекта для SSH
              <ChevronDown />
            </summary>
            <p>Первая установка</p>
            <pre>{install}</pre>
            <p>Обновление с сохранением профиля</p>
            <pre>{update}</pre>
          </details>
        </section>
      </div>
    </div>
  )
}
