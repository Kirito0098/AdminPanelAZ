import { Link } from 'react-router-dom'
import { CloudOff, Server } from 'lucide-react'
import WarperSection from './WarperSection'
import { Button } from '@/components/ui/button'
import type { Node, WarperHealthResponse } from '@/types'
import { INSTALL_CMD, formatNodeLabel } from './utils'

interface WarperInstallPromptProps {
  health: WarperHealthResponse | null
  activeNode: Node | null
}

export default function WarperInstallPrompt({ health, activeNode }: WarperInstallPromptProps) {
  const nodeLabel = formatNodeLabel(health, activeNode)

  const missing = health?.missing_components
  return (
    <WarperSection title="Управление недоступно" icon={CloudOff}>
      <p>
        На узле {nodeLabel}{' '}
        {missing?.length
          ? 'установка AZ-WARP не завершена. Отсутствуют ' + missing.join(', ')
          : 'AZ-WARP не установлен.'}
      </p>
      <p className="mt-1">Выберите узел с установленным AZ-WARP или завершите установку на текущем сервере.</p>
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
