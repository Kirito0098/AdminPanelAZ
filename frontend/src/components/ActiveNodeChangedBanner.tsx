import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { useNode } from '@/context/NodeContext'

export default function ActiveNodeChangedBanner() {
  const { activeNode, activeNodeChangedElsewhere, adoptActiveNodeChangedElsewhere } = useNode()

  if (!activeNode || !activeNodeChangedElsewhere) return null

  return (
    <SettingsAlert variant="warning" title="Администратор сменил узел" className="mb-4">
      <p>
        Сейчас работает <strong>«{activeNodeChangedElsewhere.name}»</strong>. Эта вкладка показывает{' '}
        <strong>«{activeNode.name}»</strong>, и пока вы не перейдёте, новые данные в неё не загружаются, а изменения не применяются.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={adoptActiveNodeChangedElsewhere}>
          Перейти на «{activeNodeChangedElsewhere.name}»
        </Button>
      </div>
    </SettingsAlert>
  )
}
