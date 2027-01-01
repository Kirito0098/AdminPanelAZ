import { useEffect, useState } from 'react'
import { Download, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { getCidrSnapshotInfo, checkCidrSnapshot } from '@/api/client'
import { formatDateTime } from '@/lib/datetime'
import type { CidrSnapshotInfo } from '@/types'

export default function SnapshotStatus({ disabled, download }: { disabled: boolean; download: () => void }) {
  const [info, setInfo] = useState<CidrSnapshotInfo>()
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  useEffect(() => {
    let active = true
    void (async () => {
      try {
        const current = await getCidrSnapshotInfo()
        if (active) setInfo(current)
      } catch {
        if (active) setError('Не удалось получить сведения о снимке')
      }
    })()
    return () => {
      active = false
    }
  }, [])
  const check = async () => {
    setChecking(true)
    try {
      setInfo(await checkCidrSnapshot())
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось проверить версию снимка')
    } finally {
      setChecking(false)
    }
  }
  const installed = info?.installed,
    remote = info?.check
  const same = remote?.version && remote.version === installed?.version
  const problem = error || remote?.error
  return (
    <section className="rt-release">
      <div className="rt-versions">
        <div>
          <small>Последний импорт с GitHub</small>
          <strong title={installed?.version}>{installed?.version.slice(0, 12) ?? 'Нет данных'}</strong>
          {installed?.created_at && <span>Снимок от {formatDateTime(installed.created_at)}</span>}
        </div>
        <div>
          <small>Версия на GitHub</small>
          <strong title={remote?.version ?? ''}>
            {problem
              ? 'Ошибка проверки'
              : same
                ? 'Версии совпадают'
                : (remote?.version?.slice(0, 12) ?? 'Не проверена')}
          </strong>
          {remote?.checked_at && <span>Проверка · {formatDateTime(remote.checked_at)}</span>}
        </div>
      </div>
      {problem && <p role="alert">{problem}</p>}
      {info?.last_error && <p role="alert">Последняя загрузка · {info.last_error}</p>}
      <div className="rt-release-buttons">
        <Button
          size="sm"
          variant={remote?.version && !same ? 'outline' : 'default'}
          disabled={disabled || checking}
          onClick={() => void check()}
        >
          <RefreshCw size={15} />
          {checking ? 'Проверяем…' : problem ? 'Повторить проверку' : 'Проверить обновления'}
        </Button>
        <Button
          size="sm"
          variant={remote?.version && !same ? 'default' : 'outline'}
          disabled={disabled || checking}
          aria-describedby="cidr-snapshot-hint"
          onClick={download}
        >
          <Download size={15} />
          {same ? 'Восстановить списки' : 'Готовая БД с GitHub'}
        </Button>
      </div>
    </section>
  )
}
