import type { ReactNode } from 'react'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { formatDateTime } from '@/lib/datetime'
import type { ServiceFailure } from '@/types'

interface Props {
  title: string
  unit: string
  failure: ServiceFailure
  children: ReactNode
}

export default function ServiceFailureAlert({ title, unit, failure, children }: Props) {
  const reason = failure.exit_code != null
    ? `код выхода ${failure.exit_code}`
    : failure.result === 'timeout' ? 'время ожидания истекло' : failure.result
  return (
    <SettingsAlert variant="warning" title={title}>
      <div role="status" className="space-y-1 [overflow-wrap:anywhere]">
        <p>{children}</p>
        <p className="text-xs">
          {unit} · {reason}
          {failure.failed_at ? ` · ${formatDateTime(new Date(failure.failed_at * 1000))}` : ''}
        </p>
      </div>
    </SettingsAlert>
  )
}
