import { useEffect } from 'react'

let accepted: HTMLAnchorElement | null = null

export function replayNavigation(link: HTMLAnchorElement) {
  accepted = link
  try {
    link.click()
  } finally {
    accepted = null
  }
}

/**
 * Спрашивает перед уходом со страницы с несохранёнными правками: ссылки панели, перезагрузка, закрытие вкладки.
 * shortcut: кнопка «Назад» браузера не перехватывается, для неё нужен data router (useBlocker).
 */
export function useUnsavedGuard(dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return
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
      window.removeEventListener('beforeunload', onBeforeUnload)
      document.removeEventListener('click', onClick, true)
    }
  }, [dirty])
}
