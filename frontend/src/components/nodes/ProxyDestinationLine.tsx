import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getProxyNodeStatus } from '@/api/client'
import type { Node, ProxyStatusResponse } from '@/types'

/** Строка прокси в списке узлов; настройка целиком живёт в разделе «Прокси». */
export default function ProxyDestinationLine({ node }: { node: Node }) {
  const [status, setStatus] = useState<ProxyStatusResponse | null>(null)

  useEffect(() => {
    let cancelled = false
    getProxyNodeStatus(node.id)
      .then((payload) => {
        if (!cancelled) setStatus(payload)
      })
      // Агент не ответил: остаётся сохранённый адрес, причину показывает статус узла.
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [node.id])

  return (
    <p className="flex flex-wrap items-center gap-x-2 text-xs font-normal text-muted-foreground">
      <span>
        DESTINATION{' '}
        <span className="font-mono">{status?.destination_ip ?? node.destination_ip ?? '—'}</span>
      </span>
      {status?.installed === false && (
        <span className="text-amber-700 dark:text-amber-300">proxy.sh не найден</span>
      )}
      <Link
        to="/proxy"
        aria-label={`Настроить прокси ${node.name}`}
        className="font-medium text-primary underline-offset-4 hover:underline"
      >
        Настроить
      </Link>
    </p>
  )
}
