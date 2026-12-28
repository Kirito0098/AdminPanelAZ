/**
 * Копирует текст в буфер обмена, возвращая успех.
 *
 * `navigator.clipboard` доступен только в secure context, поэтому панель,
 * открытая по `http://<ip>:8000`, нуждается в фолбэке через execCommand.
 */
export async function copyText(text: string): Promise<boolean> {
  if (
    typeof navigator !== 'undefined' &&
    typeof window !== 'undefined' &&
    window.isSecureContext &&
    navigator.clipboard?.writeText
  ) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      return copyTextFallback(text)
    }
  }
  return copyTextFallback(text)
}

function copyTextFallback(text: string): boolean {
  if (typeof document === 'undefined' || !document.body) return false
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.setAttribute('aria-hidden', 'true')
  area.style.position = 'fixed'
  area.style.top = '-1000px'
  area.style.opacity = '0'
  // Открытый диалог держит фокус внутри себя: поле вне его осталось бы невыделенным, а copy ответил бы «успешно».
  const focused = document.activeElement
  const host = focused?.closest('[role="dialog"]') ?? document.body
  host.appendChild(area)
  const selection = typeof document.getSelection === 'function' ? document.getSelection() : null
  const previousRange = selection && selection.rangeCount > 0 ? selection.getRangeAt(0) : null
  try {
    area.focus({ preventScroll: true })
    area.select()
    area.setSelectionRange(0, area.value.length)
    return document.activeElement === area && document.execCommand('copy')
  } catch {
    return false
  } finally {
    area.remove()
    if (focused instanceof HTMLElement) focused.focus({ preventScroll: true })
    if (selection && previousRange) {
      selection.removeAllRanges()
      selection.addRange(previousRange)
    }
  }
}
