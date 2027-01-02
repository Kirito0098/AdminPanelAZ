import { Link } from 'react-router-dom'
import { CloudOff, Server } from 'lucide-react'
import WarperSection from './WarperSection'
import { Button } from '@/components/ui/button'
import type { Node, WarperHealthResponse } from '@/types'
import { INSTALL_CMD, formatNodeLabel, formatMissingComponents, hasPartialInstallation } from './utils'

interface WarperInstallPromptProps {
  health: WarperHealthResponse | null
  activeNode: Node | null
}

export default function WarperInstallPrompt({ health, activeNode }: WarperInstallPromptProps) {
  const nodeLabel = formatNodeLabel(health, activeNode)

  const missing = formatMissingComponents(health)
  const partial = hasPartialInstallation(health)
  return (
    <WarperSection title="Управление недоступно" icon={CloudOff}>
      <p>
        На узле {nodeLabel}{' '}
        {partial ? 'установка AZ-WARP не завершена.' : 'AZ-WARP не установлен.'}
        {missing && <> Не найдено: <strong>{missing}</strong>.</>}
      </p>
      <p className="mt-1">Выберите узел с установленным AZ-WARP или установите его на текущем сервере.</p>
      <details className="my-4 text-sm">
        <summary className="cursor-pointer text-primary">Команда установки на узле от имени root</summary>
        <pre className="mt-2 whitespace-pre-wrap break-all rounded-lg bg-muted p-3 text-xs">{INSTALL_CMD}</pre>
      </details>
      <Button variant="outline" size="sm" asChild>
        <Link to="/nodes">
          <Server size={15} />
          Перейти к узлам
        </Link>
      </Button>
    </WarperSection>
  )
}
