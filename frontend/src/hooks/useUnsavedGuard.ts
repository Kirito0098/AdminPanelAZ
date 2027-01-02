import { useEffect } from 'react'
import type { BlockerFunction } from 'react-router-dom'

let accepted: HTMLAnchorElement | null = null
let dirtyForms = 0

// Several cards can be dirty at once, but the router supports only one blocker.
// Link clicks have their own replay path; leave redirects and node switches alone.
export const blockUnsavedHistory: BlockerFunction = ({ historyAction, currentLocation, nextLocation }) =>
  historyAction === 'POP' && dirtyForms > 0 &&
  (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search)

export function replayNavigation(link: HTMLAnchorElement) {
  accepted = link
  try {
    link.click()
  } finally {
    accepted = null
  }
}

/**
 * Спрашивает перед уходом со страницы: история браузера, ссылки панели, перезагрузка, закрытие вкладки.
 */
export function useUnsavedGuard(dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return
    dirtyForms++
    const onBeforeUnload = (event: BeforeUnloadEvent) => event.preventDefault()
    const onClick = (event: MouseEvent) => {
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const link = event.target instanceof Element ? event.target.closest('a') : null
      if (!link?.href || link.target === '_blank' || link.hasAttribute('download')) return
      const url = new URL(link.href, window.location.href)
      // На чужой адрес уводит сам браузер: спросит beforeunload.
      if (url.origin !== window.location.origin) return
      if (url.pathname === window.location.pathname && url.search === window.location.search) return
      if (link === accepted) return
      event.preventDefault()
      event.stopImmediatePropagation()
      document.dispatchEvent(new CustomEvent('panel:unsaved', { detail: link }))
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    document.addEventListener('click', onClick, true)
    return () => {
      dirtyForms--
      window.removeEventListener('beforeunload', onBeforeUnload)
      document.removeEventListener('click', onClick, true)
    }
  }, [dirty])
}
