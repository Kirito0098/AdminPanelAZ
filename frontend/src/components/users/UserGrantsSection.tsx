import { useCallback, useEffect, useState } from 'react'
import { KeySquare } from 'lucide-react'
import { ApiError, getUserConfigGrants, setUserConfigGrants } from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import UserSection from './UserSection'

/** Чужие клиенты, открытые абоненту раньше: новых разрешений панель не выдаёт, только отзывает. */
export default function UserGrantsSection({ userId }: { userId: number }) {
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const [grants, setGrants] = useState<string[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setGrants(await getUserConfigGrants(userId))
      setLoadError(null)
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    }
  }, [userId])

  useEffect(() => {
    void load()
  }, [load])

  const revoke = (grant: string) =>
    confirm({
      title: `Отозвать доступ «${grant}»?`,
      description:
        'Абонент перестанет видеть и скачивать этих клиентов. Уже скачанные файлы продолжат работать. Вернуть доступ из панели нельзя.',
      confirmLabel: 'Отозвать',
      destructive: true,
      onConfirm: async () => {
        try {
          // PUT заменяет весь список: берём свежий, чтобы не вернуть отозванное в другой вкладке.
          const next = (await getUserConfigGrants(userId)).filter((item) => item !== grant)
          await setUserConfigGrants(userId, next)
          setGrants(next)
          success('Доступ отозван')
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Не удалось отозвать доступ')
        }
      },
    })

  if (!loadError && grants.length === 0) return null

  return (
    <UserSection
      icon={KeySquare}
      title="Доп. доступ к клиентам"
      description="Чужие клиенты, которые абонент видит и скачивает. Звёздочка в конце — все имена с таким началом; имя без неё открывает и его копии с номерами от -2 до -20."
      tone="warning"
    >
      {loadError ? (
        <div className="space-y-2">
          <SettingsAlert variant="danger" title="Не удалось загрузить доп. доступ">
            {loadError}
          </SettingsAlert>
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            Повторить
          </Button>
        </div>
      ) : (
        <ul className="space-y-2">
          {grants.map((grant) => (
            <li
              key={grant}
              className="flex items-center justify-between gap-3 rounded-lg border bg-muted/20 px-3 py-2"
            >
              <span className="min-w-0 font-mono text-sm [overflow-wrap:anywhere]">{grant}</span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={`Отозвать доступ ${grant}`}
                onClick={() => revoke(grant)}
              >
                Отозвать
              </Button>
            </li>
          ))}
        </ul>
      )}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </UserSection>
  )
}
