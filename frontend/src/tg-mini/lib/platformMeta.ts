import { Laptop, Monitor, Smartphone, Terminal } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { InstallPlatform } from '@/types'

export const INSTALL_PLATFORMS: Array<{ value: InstallPlatform; label: string }> = [
  { value: 'ios', label: 'iOS' },
  { value: 'android', label: 'Android' },
  { value: 'windows', label: 'Windows' },
  { value: 'mac', label: 'macOS' },
  { value: 'linux', label: 'Linux' },
]

export const PLATFORM_ICONS: Record<InstallPlatform, LucideIcon> = {
  ios: Smartphone,
  android: Smartphone,
  windows: Monitor,
  mac: Laptop,
  linux: Terminal,
}

const DESKTOP_USER_AGENTS: Array<[RegExp, InstallPlatform]> = [
  [/Macintosh|Mac OS X/i, 'mac'],
  [/Windows/i, 'windows'],
  [/Linux|X11|CrOS/i, 'linux'],
]

function desktopPlatformFromUserAgent(userAgent: string): InstallPlatform | null {
  for (const [pattern, platform] of DESKTOP_USER_AGENTS) {
    if (pattern.test(userAgent)) return platform
  }
  return null
}

/**
 * Telegram Desktop/web не сообщает ОС в `platform` — угадываем по user agent,
 * иначе не подставляем Windows пользователю macOS/Linux (шторка открывалась
 * на чужих шагах установки).
 */
export function guessInstallPlatform(
  userAgent: string = typeof navigator === 'undefined' ? '' : navigator.userAgent,
): InstallPlatform {
  const tg = window.Telegram?.WebApp?.platform?.toLowerCase()
  if (tg === 'ios') return 'ios'
  if (tg === 'android') return 'android'
  if (tg === 'macos') return 'mac'
  if (tg === 'linux') return 'linux'
  if (tg === 'tdesktop' || tg === 'web' || tg === 'weba') {
    return desktopPlatformFromUserAgent(userAgent) ?? 'android'
  }
  return 'android'
}
