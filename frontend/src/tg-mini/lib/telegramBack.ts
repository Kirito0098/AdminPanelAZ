import { useEffect } from 'react'
import { getTelegramWebApp } from '@/tg-mini/lib/telegramInitData'

const OPEN_DIALOG = '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]'

const stack: Array<() => void> = []
let listening = false

function sync(): void {
  const button = getTelegramWebApp()?.BackButton
  if (!button) return
  if (!listening) {
    listening = true
    button.onClick(goBack)
  }
  if (stack.length > 0 || document.querySelector(OPEN_DIALOG)) button.show()
  else button.hide()
}

/** «Назад» в шапке Telegram: сначала закрывает верхнее окно, потом открытую переписку. */
function goBack(): void {
  if (document.querySelector(OPEN_DIALOG)) {
    // Esc закрывает верхнее окно Radix, а окно во время сохранения его само не пустит.
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    return
  }
  stack[stack.length - 1]?.()
}

/** Экран внутри вкладки (переписка): пока открыт, «Назад» возвращает к списку, а не закрывает приложение. */
export function useTelegramBack(active: boolean, onBack: () => void): void {
  useEffect(() => {
    if (!active) return
    stack.push(onBack)
    sync()
    return () => {
      stack.splice(stack.lastIndexOf(onBack), 1)
      sync()
    }
  }, [active, onBack])
}

/** Показывает «Назад», пока открыто любое окно: окна Radix появляются прямо в body. */
export function useTelegramDialogBack(): void {
  useEffect(() => {
    const observer = new MutationObserver(sync)
    observer.observe(document.body, { childList: true })
    return () => observer.disconnect()
  }, [])
}
