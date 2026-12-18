export function applyThemeClass(theme: 'light' | 'dark') {
  document.documentElement.classList.toggle('dark', theme === 'dark')
  try {
    localStorage.setItem('theme', theme)
  } catch {
    /* приватный режим и WebView с запрещённым DOM storage: тема всё равно применена */
  }
}

export function getStoredTheme(): 'light' | 'dark' {
  try {
    const stored = localStorage.getItem('theme')
    if (stored === 'light' || stored === 'dark') return stored
  } catch {
    /* см. applyThemeClass: старт панели не должен зависеть от хранилища */
  }
  return 'dark'
}

export function normalizeTheme(value?: string | null): 'light' | 'dark' {
  return value === 'light' ? 'light' : 'dark'
}

/** Apply theme before React mounts in the Telegram Mini App WebView. */
export function bootstrapMiniAppTheme(): void {
  const tgScheme = window.Telegram?.WebApp?.colorScheme
  if (tgScheme === 'light' || tgScheme === 'dark') {
    applyThemeClass(tgScheme)
    return
  }
  applyThemeClass(getStoredTheme())
}
