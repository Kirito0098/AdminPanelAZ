import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'

interface MiniLoadErrorProps {
  error: string
  onRetry: () => void
  retrying?: boolean
}

export default function MiniLoadError({ error, onRetry, retrying = false }: MiniLoadErrorProps) {
  return (
    <div className="tg-mini-inline-alert" role="alert">
      <p className="text-sm">{error}</p>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="mt-2"
        disabled={retrying}
        onClick={onRetry}
      >
        {retrying ? <Loader2 size={14} className="animate-spin" aria-hidden /> : null}
        Повторить
      </Button>
    </div>
  )
}
