import {
  Download,
  HeartPulse,
  Loader2,
  MoreHorizontal,
  Shield,
  Trash2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import type { Node } from '@/types'
import { scopeBulkSelection } from '@/lib/nodeBulkSelection'
import { getSelectedNodes, mtlsSwitchCandidates, rollingUpdateCandidates } from './nodeHelpers'

type NodeBulkActionsBarProps = {
  nodes: Node[]
  selectedNodeIds: number[]
  bulkBusy: boolean
  rollingUpdating: boolean
  rollPolling: boolean
  onSelectAll: () => void
  onClearSelection: () => void
  onBulkHealth: () => void
  onBulkRollingUpdate: () => void
  onBulkEnableMtls: () => void
  onBulkDelete: () => void
}

export default function NodeBulkActionsBar({
  nodes,
  selectedNodeIds,
  bulkBusy,
  rollingUpdating,
  rollPolling,
  onSelectAll,
  onClearSelection,
  onBulkHealth,
  onBulkRollingUpdate,
  onBulkEnableMtls,
  onBulkDelete,
}: NodeBulkActionsBarProps) {
  const selection = scopeBulkSelection(
    nodes.map((node) => node.id),
    selectedNodeIds,
  )
  const selected = getSelectedNodes(nodes, selection.selectedIds)
  const remoteSelected = selected.filter((node) => !node.is_local)
  const mtlsCandidates = mtlsSwitchCandidates(selected)
  const rollingCandidates = rollingUpdateCandidates(selected)
  const { allSelected, selectedCount } = selection
  const busy = bulkBusy || rollingUpdating || rollPolling
  const showActions = selectedCount > 0 || busy

  if (nodes.length === 0) return null

  return (
    <div className={showActions ? 'nx-batch' : 'mb-3'}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">
          Выбрано: {selectedCount} из {selection.visibleCount}
        </span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-7 text-xs max-md:min-h-[44px]"
          disabled={busy || allSelected}
          onClick={onSelectAll}
        >
          Выбрать все
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className={showActions ? 'h-7 text-xs max-md:min-h-[44px]' : 'hidden'}
          disabled={busy || selectedCount === 0}
          onClick={onClearSelection}
        >
          Сброс
        </Button>
        <div className={showActions ? 'hidden h-5 w-px bg-border md:block' : 'hidden'} />
        <div className={showActions ? 'hidden flex-wrap items-center gap-2 md:flex' : 'hidden'}>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 text-xs max-md:min-h-[44px]"
            disabled={busy || selectedCount === 0}
            onClick={onBulkHealth}
          >
            <HeartPulse size={12} />
            Проверить связь
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 text-xs max-md:min-h-[44px]"
            disabled={busy || selectedCount === 0 || rollingCandidates.length === 0}
            onClick={onBulkRollingUpdate}
            title={
              selectedCount > 0 && rollingCandidates.length === 0
                ? 'Обновление агентов доступно только удалённым VPN-узлам'
                : undefined
            }
          >
            {rollingUpdating || rollPolling ? (
              <Loader2 size={12} className="animate-spin" />
            ) : (
              <Download size={12} />
            )}
            Обновить агентов по очереди
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 text-xs max-md:min-h-[44px]"
            disabled={busy || mtlsCandidates.length === 0}
            onClick={onBulkEnableMtls}
            title={
              mtlsCandidates.length === 0 && remoteSelected.length > 0
                ? 'У выбранных удалённых узлов mTLS уже включён'
                : undefined
            }
          >
            <Shield size={12} />
            Включить mTLS{mtlsCandidates.length > 0 ? ` (${mtlsCandidates.length})` : ''}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="destructive"
            className="h-7 text-xs max-md:min-h-[44px]"
            disabled={busy || remoteSelected.length === 0}
            onClick={onBulkDelete}
          >
            <Trash2 size={12} />
            Удалить{remoteSelected.length > 0 ? ` (${remoteSelected.length})` : ''}
          </Button>
        </div>
        <div className={showActions ? 'md:hidden' : 'hidden'}>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs max-md:min-h-[44px]"
                disabled={busy || selectedCount === 0}
              >
                <MoreHorizontal size={12} />
                Действия с выбранными
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              <DropdownMenuItem disabled={busy || selectedCount === 0} onClick={onBulkHealth}>
                <HeartPulse size={14} />
                Проверить связь
              </DropdownMenuItem>
              <DropdownMenuItem
                disabled={busy || selectedCount === 0 || rollingCandidates.length === 0}
                onClick={onBulkRollingUpdate}
              >
                <Download size={14} />
                Обновить агентов по очереди
              </DropdownMenuItem>
              <DropdownMenuItem disabled={busy || mtlsCandidates.length === 0} onClick={onBulkEnableMtls}>
                <Shield size={14} />
                Включить mTLS{mtlsCandidates.length > 0 ? ` (${mtlsCandidates.length})` : ''}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-destructive focus:text-destructive"
                disabled={busy || remoteSelected.length === 0}
                onClick={onBulkDelete}
              >
                <Trash2 size={14} />
                Удалить{remoteSelected.length > 0 ? ` (${remoteSelected.length})` : ''}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </div>
  )
}
