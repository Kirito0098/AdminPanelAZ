import { formatDateTime } from '@/lib/datetime'
import { useState } from 'react'
import AppDialog from '@/components/shared/AppDialog'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNode } from '@/context/NodeContext'
import { isNodeHaReplica } from '@/lib/nodeHa'
import type { BackupEntry } from '@/types'

const PANEL_ONLY = 'panel-only'

export interface RestoreChoice {
  password?: string
  nodeId?: number
  skipNodeLayers?: boolean
}

interface Props {
  entry: BackupEntry
  /** Пароль уже введён при загрузке архива. */
  knownPassword?: string
  onClose: () => void
  onRestore: (choice: RestoreChoice) => void
}

export default function RestoreBackupDialog({ entry, knownPassword, onClose, onRestore }: Props) {
  const { nodes, syncGroups } = useNode()
  const hasNodeLayers = entry.components.some((component) => component === 'configs' || component === 'awg2')
  const targets = nodes.filter((node) => node.node_kind !== 'proxy' && !isNodeHaReplica(node.id, syncGroups))
  const [target, setTarget] = useState(entry.restore_node_id ? String(entry.restore_node_id) : '')
  const [password, setPassword] = useState('')
  const needsPassword = Boolean(entry.encrypted) && !knownPassword
  const targetNode = targets.find((node) => String(node.id) === target)
  const ready = (!needsPassword || password.trim() !== '') && (!hasNodeLayers || target !== '')

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!ready) return
    onRestore({
      password: knownPassword ?? (password.trim() || undefined),
      nodeId: hasNodeLayers && target !== PANEL_ONLY ? Number(target) : undefined,
      skipNodeLayers: hasNodeLayers && target === PANEL_ONLY ? true : undefined,
    })
  }

  return (
    <AppDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title="Восстановить из копии?"
      description={<>Содержимое архива «{entry.file_name}» заменит текущие данные на сервере.</>}
      footer={
        <>
          <Button type="button" variant="outline" onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" form="restore-backup-form" variant="destructive" disabled={!ready}>
            Восстановить и перезапустить
          </Button>
        </>
      }
    >
      <form id="restore-backup-form" className="space-y-4" onSubmit={submit}>
        <SettingsAlert variant="danger" title="Внимание">
          Копия от {formatDateTime(entry.created_at)}. Текущие данные панели будут перезаписаны, затем она перезапустится и несколько секунд будет недоступна. Порт,
          домен и способ публикации останутся от этого сервера. HTTPS портала нужно заново применить в «Абоненты → Портал и коды».
        </SettingsAlert>
        {hasNodeLayers && (
          <div className="space-y-2">
            <Label htmlFor="restore-node">Куда вернуть списки AntiZapret и слой AWG 2.0</Label>
            <Select value={target} onValueChange={setTarget}>
              <SelectTrigger id="restore-node">
                <SelectValue placeholder="Выберите узел" />
              </SelectTrigger>
              <SelectContent>
                {targets.map((node) => (
                  <SelectItem key={node.id} value={String(node.id)}>
                    {node.name}
                  </SelectItem>
                ))}
                <SelectItem value={PANEL_ONLY}>Никуда, только данные панели</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              {entry.node_name ? `Сняты с узла «${entry.node_name}».` : 'Архив не хранит, с какого узла они сняты.'}{' '}
              {targetNode
                ? `На узле «${targetNode.name}» они будут заменены, нынешние сохранятся на сервере панели.`
                : target === ''
                  ? 'Такого узла в панели нет, выберите сами.'
                  : 'Узлы не изменятся.'}
            </p>
          </div>
        )}
        {needsPassword && (
          <div className="space-y-2">
            <Label htmlFor="restore-password">Пароль бэкапа</Label>
            <Input
              id="restore-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </div>
        )}
      </form>
    </AppDialog>
  )
}
