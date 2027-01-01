import { useEffect, useRef, useState } from 'react'
import ConfirmDialog from './ConfirmDialog'
import { replayNavigation } from '@/hooks/useUnsavedGuard'

export function UnsavedNavigation() {
  const [link, setLink] = useState<HTMLAnchorElement | null>(null)
  const href = useRef('')
  useEffect(() => {
    function show(event: Event) {
      const anchor = (event as CustomEvent<HTMLAnchorElement>).detail
      href.current = anchor.href
      setLink(anchor)
    }
    document.addEventListener('panel:unsaved', show)
    return () => document.removeEventListener('panel:unsaved', show)
  }, [])
  return (
    <ConfirmDialog
      open={!!link}
      onOpenChange={(open) => {
        if (!open) setLink(null)
      }}
      title="Уйти без сохранения?"
      description="Изменения на этой странице будут потеряны."
      destructive
      confirmLabel="Уйти без сохранения"
      cancelLabel="Остаться"
      onConfirm={() => {
        setLink(null)
        if (link?.isConnected && link.href === href.current) replayNavigation(link)
      }}
    />
  )
}
