import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getProxyNodeStatus } from '@/api/client'
import type { Node, ProxyStatusResponse } from '@/types'

/** Строка прокси в списке узлов; настройка целиком живёт в разделе «Прокси». */
export default function ProxyDestinationLine({ node }: { node: Node }) {
  return <Destination key={`${node.id}:${node.host}:${node.port}`} node={node} />
}

function Destination({ node }: { node: Node }) {
  const [status, setStatus] = useState<ProxyStatusResponse | null>()

  useEffect(() => {
    let cancelled = false
    getProxyNodeStatus(node.id)
      .then((payload) => {
        if (!cancelled) setStatus(payload)
      })
      .catch(() => {
        if (!cancelled) setStatus(null)
      })
    return () => {
      cancelled = true
    }
  }, [node.id])

  return (
    <p className="flex flex-wrap items-center gap-x-2 text-xs font-normal text-muted-foreground">
      <span role="status">
        DESTINATION{' '}
        {status === undefined ? (
          'Проверяем…'
        ) : status === null ? (
          <span className="text-amber-700 dark:text-amber-300">
            Статус недоступен
            {node.destination_ip && <> · устаревшие данные: <code>{node.destination_ip}</code></>}
          </span>
        ) : (
          <span className="font-mono">{status.destination_ip || 'Не настроено'}</span>
        )}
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
