import { applyThemeClass } from '@/lib/theme'
import { getTelegramWebApp } from '@/tg-mini/lib/telegramInitData'

const THEME_PARAM_KEYS = [
  'bg_color',
  'text_color',
  'hint_color',
  'link_color',
  'button_color',
  'button_text_color',
  'secondary_bg_color',
] as const

type TgWebApp = NonNullable<ReturnType<typeof getTelegramWebApp>>

function syncTelegramThemeParams(tg: TgWebApp): void {
  applyThemeClass(tg.colorScheme === 'light' ? 'light' : 'dark')

  const root = document.documentElement
  for (const key of THEME_PARAM_KEYS) {
    const value = tg.themeParams?.[key]
    root.style.setProperty(`--tg-theme-${key.replace(/_/g, '-')}`, value ?? '')
  }

  const mainButtonVisible = Boolean(tg.MainButton?.isVisible)
  root.style.setProperty('--tg-main-button-height', mainButtonVisible ? '3rem' : '0px')
  root.classList.toggle('tg-main-button-visible', mainButtonVisible)
}

let boundTg: TgWebApp | null = null

const onThemeChanged = () => {
  if (boundTg) syncTelegramThemeParams(boundTg)
}

const onViewportChanged = () => {
  if (boundTg) syncTelegramThemeParams(boundTg)
}

/**
 * Идемпотентна: main.tsx и TgAuthProvider зовут её оба (медленный WebView может
 * отдать WebApp позже первого кадра), но подписка на события остаётся ровно одна.
 */
export function initTelegramWebApp(): void {
  const tg = getTelegramWebApp()
  if (!tg) return

  tg.ready()
  tg.expand()
  syncTelegramThemeParams(tg)

  if (boundTg === tg) return
  if (boundTg) {
    boundTg.offEvent?.('themeChanged', onThemeChanged)
    boundTg.offEvent?.('viewportChanged', onViewportChanged)
  }
  tg.onEvent('themeChanged', onThemeChanged)
  tg.onEvent('viewportChanged', onViewportChanged)
  boundTg = tg
}
