import { useEffect, useRef, useState } from 'react'
import { useBlocker } from 'react-router-dom'
import ConfirmDialog from './ConfirmDialog'
import { blockUnsavedHistory, replayNavigation } from '@/hooks/useUnsavedGuard'

export function UnsavedNavigation() {
  const blocker = useBlocker(blockUnsavedHistory)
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
      open={!!link || blocker.state === 'blocked'}
      onOpenChange={(open) => {
        if (open) return
        setLink(null)
        blocker.reset?.()
      }}
      title="Уйти без сохранения?"
      description="Изменения на этой странице будут потеряны."
      destructive
      confirmLabel="Уйти без сохранения"
      cancelLabel="Остаться"
      onConfirm={() => {
        setLink(null)
        if (blocker.state === 'blocked') blocker.proceed()
        else if (link?.isConnected && link.href === href.current) replayNavigation(link)
      }}
    />
  )
}
