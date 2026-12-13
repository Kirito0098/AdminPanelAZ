/// <reference types="vite/client" />

interface TelegramWebApp {
  ready: () => void
  expand: () => void
  close: () => void
  openLink: (url: string) => void
  openTelegramLink?: (url: string) => void
  showAlert?: (message: string, callback?: () => void) => void
  MainButton?: {
    isVisible?: boolean
  }
  onEvent: (eventType: string, callback: () => void) => void
  offEvent?: (eventType: string, callback: () => void) => void
  HapticFeedback?: {
    notificationOccurred: (type: 'error' | 'success' | 'warning') => void
    selectionChanged?: () => void
  }
  initData: string
  initDataUnsafe: Record<string, unknown>
  themeParams: Record<string, string | undefined>
  colorScheme: 'light' | 'dark'
  platform?: string
}

interface Window {
  Telegram?: {
    WebApp: TelegramWebApp
  }
}
