import { Loader2, TriangleAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'

interface MiniConfirmDialogProps {
  open: boolean
  title: string
  description: string
  confirmLabel: string
  cancelLabel?: string
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export default function MiniConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel = 'Отмена',
  busy = false,
  onConfirm,
  onCancel,
}: MiniConfirmDialogProps) {
  return (
    <Dialog open={open} onOpenChange={(next) => !next && !busy && onCancel()}>
      <DialogContent className="max-w-md" hideClose>
        <div className="flex items-start gap-3 pt-2">
          <div className="tg-mini-warper-icon" aria-hidden>
            <TriangleAlert size={22} />
          </div>
          <div className="min-w-0">
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </div>
        </div>
        <div className="flex flex-col gap-2 pt-2">
          <Button
            type="button"
            variant="destructive"
            className="w-full gap-2"
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : null}
            {confirmLabel}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="w-full"
            disabled={busy}
            onClick={onCancel}
          >
            {cancelLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
