import { useRef, useState } from 'react'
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
  onConfirm: () => void | Promise<unknown>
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
  const cancelRef = useRef<HTMLButtonElement>(null)
  const [pending, setPending] = useState(false)
  const isBusy = busy || pending

  const handleConfirm = async () => {
    if (isBusy) return
    setPending(true)
    try {
      await onConfirm()
    } catch {
      // Вызывающая сторона сама показывает ошибку; диалог остаётся открытым для повтора.
    } finally {
      setPending(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && !isBusy && onCancel()}>
      <DialogContent
        className="max-w-md"
        hideClose
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          cancelRef.current?.focus()
        }}
      >
        <div className="flex items-start gap-3 pt-2">
          <div className="tg-mini-icon-tile" aria-hidden>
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
            disabled={isBusy}
            onClick={() => void handleConfirm()}
          >
            {isBusy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : null}
            {confirmLabel}
          </Button>
          <Button
            ref={cancelRef}
            type="button"
            variant="ghost"
            className="w-full"
            disabled={isBusy}
            onClick={onCancel}
          >
            {cancelLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
