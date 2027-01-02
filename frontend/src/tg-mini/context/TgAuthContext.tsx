import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '@/api/client'
import { isDocumentHidden } from '@/hooks/useIntervalWhenVisible'
import { setActiveTimeZone } from '@/lib/datetime'
import { getFeatureModules } from '@/api/settings'
import {
  clearTgToken,
  getTgSettings,
  getTgToken,
  refreshTgSessionFromInitData,
} from '@/tg-mini/api'
import { initTelegramWebApp } from '@/tg-mini/lib/telegramWebAppInit'
import { getTelegramWebApp, TG_MINI_NO_INIT_DATA, waitForTelegramInitData } from '@/tg-mini/lib/telegramInitData'
import type { TgMiniSettings } from '@/types'

type AuthStatus = 'loading' | 'authenticated' | 'error' | 'no-telegram'

export type LoginIssue = 'unlinked' | 'disabled' | 'expired' | 'invalid' | 'offline' | 'temporary' | 'limited'

function loginIssue(err: unknown): LoginIssue {
  if (!(err instanceof ApiError)) return 'temporary'
  if (err.status === 0) return 'offline'
  if (err.status === 429) return 'limited'
  if (err.status === 401) {
    const data = err.payload
    if (data && typeof data === 'object' && 'code' in data) {
      if (data.code === 'tg_unlinked') return 'unlinked'
      if (data.code === 'tg_disabled') return 'disabled'
      if (data.code === 'tg_expired') return 'expired'
    }
    return 'invalid'
  }
  return 'temporary'
}

const FEATURE_REFRESH_RETRY_DELAY_MS = 3_000
const FEATURE_VISIBILITY_REFRESH_COOLDOWN_MS = 60_000

interface TgAuthContextValue {
  status: AuthStatus
  error: string | null
  issue: LoginIssue | null
  settings: TgMiniSettings | null
  features: Record<string, boolean>
  featuresReady: boolean
  isAdmin: boolean
  retryAuth: () => Promise<void>
}

const TgAuthContext = createContext<TgAuthContextValue | null>(null)

export function TgAuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [error, setError] = useState<string | null>(null)
  const [issue, setIssue] = useState<LoginIssue | null>(null)
  const [settings, setSettings] = useState<TgMiniSettings | null>(null)
  const [features, setFeatures] = useState<Record<string, boolean>>({})
  const [featuresReady, setFeaturesReady] = useState(false)
  const featureRetryTimeoutRef = useRef<number | null>(null)
  const lastFeatureAttemptAtRef = useRef(0)

  const loadSettings = useCallback(async (opts?: { retry?: boolean }) => {
    const data = await getTgSettings({ retry: opts?.retry ?? true })
    setSettings(data)
    if (data.timezone) setActiveTimeZone(data.timezone)
    return data
  }, [])

  const clearFeatureRetry = useCallback(() => {
    if (featureRetryTimeoutRef.current === null) return
    window.clearTimeout(featureRetryTimeoutRef.current)
    featureRetryTimeoutRef.current = null
  }, [])

  const refreshFeatures = useCallback(async (opts?: { allowRetry?: boolean; markReadyOnSettle?: boolean }) => {
    if (opts?.allowRetry !== false) {
      clearFeatureRetry()
    }
    lastFeatureAttemptAtRef.current = Date.now()
    let scheduledRetry = false

    try {
      const data = await getFeatureModules()
      setFeatures(data.features || {})
    } catch {
      if (opts?.allowRetry !== false) {
        scheduledRetry = true
        featureRetryTimeoutRef.current = window.setTimeout(() => {
          featureRetryTimeoutRef.current = null
          void refreshFeatures({ allowRetry: false, markReadyOnSettle: opts?.markReadyOnSettle })
        }, FEATURE_REFRESH_RETRY_DELAY_MS)
      } else {
        setFeatures({})
      }
    } finally {
      if (opts?.markReadyOnSettle && !scheduledRetry) {
        setFeaturesReady(true)
      }
    }
  }, [clearFeatureRetry])

  const authenticate = useCallback(async () => {
    setIssue(null)
    const tg = getTelegramWebApp()
    const initData = await waitForTelegramInitData(tg)
    if (!initData) {
      setStatus('no-telegram')
      setError(TG_MINI_NO_INIT_DATA)
      setFeatures({})
      setFeaturesReady(false)
      return
    }

    setStatus('loading')
    setError(null)

    try {
      // Do not auto-refresh on 401 here: tgFetch retry would call /auth, then we
      // would call /auth again below — duplicate "TG ID не привязан" notifies.
      if (getTgToken()) {
        try {
          // Authenticate as soon as settings succeed — features must not block Mini App.
          await loadSettings({ retry: false })
          setFeaturesReady(false)
          setStatus('authenticated')
          void refreshFeatures({ markReadyOnSettle: true })
          return
        } catch (err) {
          if (!(err instanceof ApiError && err.status === 401)) {
            throw err
          }
          clearTgToken()
        }
      }

      await refreshTgSessionFromInitData(initData)
      await loadSettings({ retry: false })
      setFeaturesReady(false)
      setStatus('authenticated')
      void refreshFeatures({ markReadyOnSettle: true })
    } catch (err) {
      clearTgToken()
      const message = err instanceof ApiError ? err.message : 'Ошибка авторизации'
      setError(message)
      setIssue(loginIssue(err))
      setSettings(null)
      setFeatures({})
      setFeaturesReady(false)
      setStatus('error')
    }
  }, [loadSettings, refreshFeatures])

  useEffect(() => {
    initTelegramWebApp()
    void authenticate()
  }, [authenticate])

  useEffect(() => {
    if (status !== 'authenticated') return

    const onVisibilityChange = () => {
      if (isDocumentHidden()) return
      if (Date.now() - lastFeatureAttemptAtRef.current < FEATURE_VISIBILITY_REFRESH_COOLDOWN_MS) return
      void refreshFeatures()
    }

    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [refreshFeatures, status])

  useEffect(() => () => {
    clearFeatureRetry()
  }, [clearFeatureRetry])

  const value = useMemo(
    () => ({
      status,
      error,
      issue,
      settings,
      features,
      featuresReady,
      isAdmin: settings?.role === 'admin',
      retryAuth: authenticate,
    }),
    [authenticate, error, issue, features, featuresReady, settings, status],
  )

  return <TgAuthContext.Provider value={value}>{children}</TgAuthContext.Provider>
}

export function useTgAuth() {
  const ctx = useContext(TgAuthContext)
  if (!ctx) throw new Error('useTgAuth must be used within TgAuthProvider')
  return ctx
}
