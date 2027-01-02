import { Link } from 'react-router-dom'
import { Server } from 'lucide-react'

import { Button } from '@/components/ui/button'
import type { Awg2HealthResponse, Node } from '@/types'
import Awg2InstallDialog from './Awg2InstallDialog'
import { AWG2_INSTALL_CMD, formatAwg2NodeLabel } from './utils'

interface Awg2InstallPromptProps {
  health: Awg2HealthResponse | null
  activeNode: Node | null
  /** HA replica: установка слоя недоступна. */
  readonly?: boolean
  onInstalled?: () => void
}

export default function Awg2InstallPrompt({
  health,
  activeNode,
  readonly = false,
  onInstalled,
}: Awg2InstallPromptProps) {
  const nodeLabel = formatAwg2NodeLabel(health, activeNode)
  const installCmd = health?.install_command?.trim() || AWG2_INSTALL_CMD

  return (
    <section className="aw-install">
      <strong>
        <Server size={16} />
        AWG 2.0 не установлен
      </strong>
      <p>
        Узел · {nodeLabel}. Для установки нужна работающая база AntiZapret. Базовую установку и перезагрузку выполняйте
        по SSH.
      </p>
      {!!health?.missing_components?.length && <p>Отсутствуют {health.missing_components.join(', ')}</p>}
      {health?.ports_pinned && <p>На узле уже есть services.env. Проверьте неполную установку по SSH.</p>}
      <div className="aw-buttons">
        <Awg2InstallDialog
          key={health?.node_id}
          nodeLabel={nodeLabel}
          nodeId={health?.node_id}
          portsSupported={health?.install_ports_supported}
          mode="install"
          triggerLabel="Установить из панели"
          disabled={readonly || health?.ports_pinned}
          onCompleted={onInstalled}
        />
        <Button variant="outline" size="sm" asChild>
          <Link to="/nodes">Перейти к узлам</Link>
        </Button>
      </div>
      <details>
        <summary>Установка через SSH от имени root</summary>
        <pre className="mt-2 rounded-lg bg-muted p-3 text-xs">{installCmd}</pre>
      </details>
    </section>
  )
}
