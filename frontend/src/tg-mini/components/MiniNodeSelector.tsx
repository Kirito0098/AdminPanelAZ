import { useCallback, useEffect, useState } from 'react'
import { Loader2, Server } from 'lucide-react'
import { ApiError } from '@/api/client'
import { onActiveNodeChanged } from '@/lib/expectedNode'
import MiniConfirmDialog from './MiniConfirmDialog'
import { activateTgNode, getTgNodes } from '@/tg-mini/api'
import type { TgMiniNode } from '@/types'

interface MiniNodeSelectorProps {
  /** Called after the active node actually changed, so the page can reload its data. */
  onChanged?: () => void
}

function nodeCaption(node: TgMiniNode): string {
  const parts = [node.name]
  if (node.ha_role === 'primary') parts.push('основной')
  if (node.ha_role === 'replica') parts.push('реплика')
  if (node.status === 'offline') parts.push('офлайн')
  if (node.node_kind === 'proxy') parts.push('прокси')
  return parts.join(' · ')
}

function isSelectable(node: TgMiniNode): boolean {
  return node.ha_role !== 'replica' && (node.node_kind || 'vpn') !== 'proxy'
}

/** Compact active-node switcher for admin pages (replaces the old «Узлы» tab). */
export default function MiniNodeSelector({ onChanged }: MiniNodeSelectorProps) {
  const [nodes, setNodes] = useState<TgMiniNode[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [pending, setPending] = useState<TgMiniNode | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const data = await getTgNodes()
      setError(null)
      setNodes(data.nodes)
      setActiveId(data.active_node_id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Не удалось загрузить узлы')
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // Узел сменили снаружи (коллега, бот, другая вкладка): запись уже отклонена с 409, поэтому
  // перечитываем список (getTgNodes обновит ожидаемый узел) и просим страницу перезагрузиться.
  useEffect(
    () =>
      onActiveNodeChanged(() => {
        setPending(null)
        void load().then(() => onChanged?.())
      }),
    [load, onChanged],
  )

  const change = async () => {
    if (!pending || busy) return
    const nextId = pending.id
    setBusy(true)
    setError(null)
    try {
      const result = await activateTgNode(nextId)
      setActiveId(result.node.id)
      await load()
      onChanged?.()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Ошибка переключения узла')
    } finally {
      setPending(null)
      setBusy(false)
    }
  }

  if (!nodes.length && !error) return null

  return (
    <div className="tg-mini-node">
      {nodes.length > 0 && (
        <label>
          <Server size={17} className="text-primary shrink-0" aria-hidden />
          <span>Основной узел</span>
          <select
            value={activeId ?? ''}
            onChange={(event) => {
              const next = nodes.find((node) => node.id === Number(event.currentTarget.value))
              if (next && next.id !== activeId && isSelectable(next)) setPending(next)
            }}
            disabled={busy || !nodes.some((node) => node.id !== activeId && isSelectable(node))}
            aria-label="Основной узел"
          >
            {activeId == null && <option value="">Не выбран</option>}
            {nodes.map((node) => (
              <option key={node.id} value={node.id} disabled={!isSelectable(node)}>
                {nodeCaption(node)}
              </option>
            ))}
          </select>
          {busy && <Loader2 size={16} className="animate-spin shrink-0" aria-hidden />}
        </label>
      )}
      {error && (
        <div role="alert" className="text-sm text-destructive-text">
          {error} <button type="button" className="underline" onClick={() => void load()}>Повторить</button>
        </div>
      )}
      {pending && (
        <MiniConfirmDialog
          open
          title={'Сделать «' + pending.name + '» основным узлом?'}
          description="Новые конфигурации пользователей, бот, Mini App и автоматические копии перейдут на этот узел. Уже выданные конфигурации останутся на прежних узлах."
          confirmLabel="Сделать основным"
          busy={busy}
          onCancel={() => setPending(null)}
          onConfirm={change}
        />
      )}
    </div>
  )
}
