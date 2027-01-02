import { useEffect, useState } from 'react'
import { FileText, Save } from 'lucide-react'
import {
  ApiError,
  getRoutingProviderContent,
  saveRoutingProviderContent,
} from '@/api/client'
import AppDialog from '@/components/shared/AppDialog'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { useNotifications } from '@/context/NotificationContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { createLatestRequest } from '@/lib/latestRequest'

const READONLY_HINT = 'HA-реплика: файл провайдера можно изменить только на главном узле.'

interface ProviderEditorDialogProps {
  onSaved?: () => void
  filename: string | null
  providerName?: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export default function ProviderEditorDialog({
  onSaved,
  filename,
  providerName,
  open,
  onOpenChange,
}: ProviderEditorDialogProps) {
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const readonly = useHaReplicaReadonly()
  const [content, setContent] = useState('')
  const [cidrCount, setCidrCount] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  // Файл, чьё содержимое сейчас в редакторе: сохранять можно только его.
  const [loadedFilename, setLoadedFilename] = useState<string | null>(null)
  const [confirmEmpty, setConfirmEmpty] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [latestLoad] = useState(() => createLatestRequest<string | null>(null))

  useEffect(() => {
    if (!open || !filename) return
    // Новый запрос — старое содержимое чужого файла недопустимо даже на долю секунды.
    setContent('')
    setCidrCount(null)
    setLoadedFilename(null)
    setLoadError(null)
    latestLoad.reset(filename)
    const isCurrent = latestLoad.begin()
    setLoading(true)
    getRoutingProviderContent(filename)
      .then((data) => {
        if (!isCurrent()) return
        setContent(data.content)
        setCidrCount(data.cidr_count)
        setLoadedFilename(filename)
      })
      .catch((err) => {
        if (!isCurrent()) return
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки файла провайдера'
        setLoadError(message)
        notifyError(message)
      })
      .finally(() => {
        if (isCurrent()) setLoading(false)
      })
  }, [open, filename, notifyError, latestLoad, reloadKey])

  const handleSave = async () => {
    if (readonly || saving || !filename || loadedFilename !== filename) return
    setSaving(true)
    try {
      const result = await saveRoutingProviderContent(filename, content)
      setCidrCount(result.cidr_count)
      onSaved?.()
      success(`Файл ${providerName || filename} сохранён`)
      if (result.warnings?.length) {
        notifyWarning(result.warnings.join('; '))
      }
      onOpenChange(false)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  const requestSave = () => {
    if (readonly || saving || !filename || loadedFilename !== filename) return
    if (!content.trim()) {
      setConfirmEmpty(true)
      return
    }
    void handleSave()
  }

  return (
    <>
      <AppDialog className="rt-modal rt-editor"
        open={open}
        onOpenChange={onOpenChange}
        title={
          <span className="flex items-center gap-2">
            <FileText size={18} />
            {providerName || filename || 'Провайдер'}
          </span>
        }
        description={
          filename
            ? `Файл на узле · ${filename}${cidrCount != null ? ` · ${cidrCount} CIDR` : ''}`
            : undefined
        }
        footer={
          <>
            <Button variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>
              Отмена
            </Button>
            <Button
              onClick={() => requestSave()}
              disabled={readonly || loading || saving || !filename || loadedFilename !== filename}
              title={readonly ? READONLY_HINT : undefined}
            >
              <Save size={14} className="mr-1" />
              {saving ? 'Сохранение...' : 'Сохранить'}
            </Button>
          </>
        }
      >
        {readonly && (
          <p className="mb-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {READONLY_HINT}
          </p>
        )}
        {loading ? (
          <Spinner label="Загрузка содержимого..." className="py-12" />
        ) : loadError ? (
          <LoadError
            title="Не удалось загрузить файл"
            message={loadError}
            onRetry={() => setReloadKey((key) => key + 1)}
          />
        ) : (
          <>
            {content.trim().length === 0 && (
              <p className="mb-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                Файл пуст — сохранение очистит список провайдера на узле.
              </p>
            )}
            <div className="rt-editor-label"><strong>Сети IPv4</strong><span>По одной сети в строке</span></div>
            <Textarea
              disabled={readonly || saving}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              aria-label="Сети провайдера" className="rounded-xl font-mono text-xs leading-6"
              spellCheck={false}
            />
          </>
        )}
      </AppDialog>
      <ConfirmDialog className="rt-modal rt-confirm"
        open={confirmEmpty}
        onOpenChange={setConfirmEmpty}
        title="Очистить файл провайдера?"
        description={`Содержимое ${filename ?? ''} будет сохранено пустым. Маршруты провайдера исчезнут после следующего применения маршрутизации, а для custom-ips.txt пустой список выгрузится в CIDR-БД.`}
        destructive
        confirmLabel="Сохранить пустым"
        onConfirm={async () => {
          setConfirmEmpty(false)
          await handleSave()
        }}
      />
    </>
  )
}
