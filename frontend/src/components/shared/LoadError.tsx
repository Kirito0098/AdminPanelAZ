import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'

/** Сбой загрузки: вместо пустого или «выключенного» состояния — причина и повтор. */
export default function LoadError({
  title,
  message,
  onRetry,
}: {
  title: string
  message: string
  onRetry: () => void
}) {
  return (
    <SettingsAlert variant="danger" title={title}>
      <p>{message}</p>
      <Button type="button" variant="outline" size="sm" className="mt-3" onClick={onRetry}>
        Повторить
      </Button>
    </SettingsAlert>
  )
}
