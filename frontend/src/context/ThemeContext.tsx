import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { ApiError, updateSettings } from '@/api/client'
import { applyThemeClass, getStoredTheme, normalizeTheme } from '@/lib/theme'
import { useNotifications } from './NotificationContext'
import { useAuth } from './AuthContext'

interface ThemeContextValue {
  theme: 'light' | 'dark'
  toggleTheme: () => Promise<void>
  setTheme: (theme: 'light' | 'dark') => Promise<void>
}

const ThemeContext = createContext<ThemeContextValue | null>(null)

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const { user, refreshUser } = useAuth()
  const { error: notifyError } = useNotifications()
  const [theme, setThemeState] = useState<'light' | 'dark'>(getStoredTheme)
  const profileTheme = user?.theme

  useEffect(() => {
    if (!profileTheme) return
    const next = normalizeTheme(profileTheme)
    applyThemeClass(next)
    setThemeState(next)
  }, [profileTheme])

  const setTheme = useCallback(
    async (t: 'light' | 'dark') => {
      const previous = theme
      applyThemeClass(t)
      setThemeState(t)
      if (!user) return
      try {
        await updateSettings({ theme: t })
        await refreshUser()
      } catch (err) {
        applyThemeClass(previous)
        setThemeState(previous)
        notifyError(
          err instanceof ApiError ? err.message : 'Не удалось сохранить тему оформления',
        )
      }
    },
    [theme, user, refreshUser, notifyError],
  )

  const toggleTheme = useCallback(async () => {
    await setTheme(theme === 'dark' ? 'light' : 'dark')
  }, [setTheme, theme])

  const value = useMemo(() => ({ theme, toggleTheme, setTheme }), [theme, toggleTheme, setTheme])

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme() {
  const ctx = useContext(ThemeContext)
  if (!ctx) throw new Error('useTheme must be used within ThemeProvider')
  return ctx
}
