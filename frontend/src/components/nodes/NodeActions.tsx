import { Download, Eye, HeartPulse, KeyRound, Loader2, Pencil, RefreshCw, Server, Star, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { Node, NodeTransportId } from '@/types'
import NodeTransportSelect from './NodeTransportSelect'

type NodeActionsProps = {
  node: Node
  /** Открыт в этой вкладке. */
  isActive: boolean
  /** С ним работают пользователи, бот и Mini App. */
  isDefault: boolean
  isReplica: boolean
  isProxy: boolean
  healthLoading: boolean
  activateLoading: boolean
  onActivate: () => void
  onMakeDefault: () => void
  onHealth: () => void
  onUpdate: () => void
  onRestart: () => void
  onRotateKey: () => void
  onTransportChange: (transport: NodeTransportId) => void
  onConfigureSsh?: () => void
  onEdit: () => void
  onDelete: () => void
  /** Stage 4: выдать сервер пользователям (показывается только для доступных серверов). */
  onAssignToUsers?: () => void
  compact?: boolean
}

export default function NodeActions({
  node,
  isActive,
  isDefault,
  isReplica,
  isProxy,
  healthLoading,
  activateLoading,
  onActivate,
  onMakeDefault,
  onHealth,
  onUpdate,
  onRestart,
  onRotateKey,
  onTransportChange,
  onConfigureSsh,
  onEdit,
  onDelete,
  onAssignToUsers,
  compact = false,
}: NodeActionsProps) {
  const btnSize = compact ? 'icon' : 'sm'
  const iconSize = compact ? 16 : 14

  return (
    <div className={cn('flex flex-wrap items-center', compact ? 'justify-end gap-0.5' : 'gap-2')}>
      <div className="nx-actions">
        <div>
          <h4>Управление</h4>{' '}
          {!isProxy && !isReplica && !isActive && (
            <Button
              variant={compact ? 'ghost' : 'outline'}
              size={btnSize}
              title="Открыть узел только у вас"
              aria-label="Открыть"
              disabled={activateLoading}
              onClick={onActivate}
            >
              {activateLoading ? <Loader2 size={iconSize} className="animate-spin" /> : <Eye size={iconSize} />}
              {!compact && 'Открыть'}
            </Button>
          )}
          {!isProxy && !isReplica && !isDefault && (
            <Button
              variant={compact ? 'ghost' : 'outline'}
              size={btnSize}
              title="Сделать узел основным для пользователей"
              aria-label="Сделать основным для пользователей"
              onClick={onMakeDefault}
            >
              <Star size={iconSize} />
              {!compact && 'Сделать основным для пользователей'}
            </Button>
          )}
          <Button
            variant={compact ? 'ghost' : 'outline'}
            size={btnSize}
            title="Здоровье"
            aria-label="Здоровье"
            disabled={healthLoading}
            onClick={onHealth}
          >
            {healthLoading ? <Loader2 size={iconSize} className="animate-spin" /> : <HeartPulse size={iconSize} />}
            {!compact && 'Проверить связь'}
          </Button>
          {onAssignToUsers && (
            <Button
              variant={compact ? 'ghost' : 'outline'}
              size={btnSize}
              title="Выдать этот сервер пользователям"
              onClick={onAssignToUsers}
            >
              <Server size={iconSize} />
              {!compact && 'Выдать пользователям'}
            </Button>
          )}
          <Button
            variant={compact ? 'ghost' : 'outline'}
            size={btnSize}
            title={node.is_local ? 'Переименовать' : 'Редактировать'}
            onClick={onEdit}
          >
            <Pencil size={iconSize} />
            {!compact && (node.is_local ? 'Переименовать' : 'Изменить')}
          </Button>
        </div>
        {!node.is_local && (
          <div>
            <h4>Связь с агентом</h4>{' '}
            {!node.is_local && (
              <>
                <NodeTransportSelect
                  node={node}
                  compact={compact}
                  onChange={onTransportChange}
                  onConfigureSsh={onConfigureSsh}
                />
              </>
            )}
            {!isProxy && !node.is_local && (
              <Button variant={compact ? 'ghost' : 'outline'} size={btnSize} title="Обновление узла" onClick={onUpdate}>
                <Download size={iconSize} />
                {!compact && 'Обновить агент'}
              </Button>
            )}
          </div>
        )}
        {!node.is_local && (
          <div className="nx-risk">
            <h4>Требуют подтверждения</h4>{' '}
            {!isProxy && !node.is_local && (
              <Button
                variant={compact ? 'ghost' : 'outline'}
                size={btnSize}
                title="Перезапуск node agent"
                onClick={onRestart}
              >
                <RefreshCw size={iconSize} />
                {!compact && 'Перезапустить агент'}
              </Button>
            )}
            {!isProxy && (
              <Button
                variant={compact ? 'ghost' : 'outline'}
                size={btnSize}
                title="Ротация API-ключа"
                onClick={onRotateKey}
              >
                <KeyRound size={iconSize} />
                {!compact && 'Сменить ключ'}
              </Button>
            )}{' '}
            {!node.is_local && (
              <Button
                variant={compact ? 'ghost' : 'outline'}
                size={btnSize}
                title="Удалить"
                className="text-destructive hover:text-destructive"
                onClick={onDelete}
              >
                <Trash2 size={iconSize} />
                {!compact && 'Удалить'}
              </Button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
