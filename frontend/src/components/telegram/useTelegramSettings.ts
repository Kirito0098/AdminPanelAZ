import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react'
import {
  ApiError,
  deleteTelegramWebhook,
  getAdminNotifySettings,
  getTelegramLinkedUsers,
  getTelegramSettings,
  registerTelegramWebhook,
  testAdminNotify,
  testAdminNotifyEvent,
  testNocReportPreview,
  testNocWeeklyImagePreview,
  testTelegram,
  updateAdminNotifySettings,
  updateTelegramSettings,
  updateUser,
} from '@/api/client'
import { useNotifications } from '@/context/NotificationContext'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { copyText } from '@/lib/clipboard'
import { notifyRecipientsSummary } from './notifyRecipients'
import type { AdminNotifySettings, ReminderSettings, TelegramLinkedUser, TelegramSettings } from '@/types'

export type TelegramAuthMethod = 'oidc' | 'legacy' | 'none'

function normalizeAuthMethod(value: string | null | undefined): TelegramAuthMethod {
  return value === 'oidc' || value === 'none' ? value : 'legacy'
}

function sameIdSet(left: readonly number[], right: readonly number[]): boolean {
  if (left.length !== right.length) return false
  const set = new Set(left)
  return right.every((id) => set.has(id))
}

export type TelegramSection = 'bot' | 'miniapp' | 'interactive' | 'relay' | 'notify'

function savedChatIds(tg: TelegramSettings): string[] {
  if (tg.chat_ids?.length) return tg.chat_ids
  return tg.chat_id ? [tg.chat_id] : []
}

function graceSecondsToMinutes(seconds: number | null | undefined): string {
  return String(Math.max(1, Math.round((seconds ?? 180) / 60)))
}

export const REMINDER_LIMITS: Record<keyof ReminderSettings, { min: number; max: number }> = {
  access_days: { min: 1, max: 90 },
  cert_days: { min: 1, max: 90 },
  repeat_days: { min: 1, max: 30 },
  traffic_percent: { min: 50, max: 99 },
}

const REMINDER_KEYS = Object.keys(REMINDER_LIMITS) as (keyof ReminderSettings)[]

export type ReminderForm = Record<keyof ReminderSettings, string>

function reminderForm(saved: ReminderSettings | null | undefined): ReminderForm | null {
  if (!saved) return null
  return Object.fromEntries(REMINDER_KEYS.map((key) => [key, String(saved[key])])) as ReminderForm
}

/** Пустое или нечисловое поле остаётся прежним, число вне границ — ближайшая граница. */
function parseReminderForm(form: ReminderForm, saved: ReminderSettings): ReminderSettings {
  const next = { ...saved }
  for (const key of REMINDER_KEYS) {
    const parsed = Number.parseInt(form[key], 10)
    const { min, max } = REMINDER_LIMITS[key]
    if (Number.isFinite(parsed)) next[key] = Math.max(min, Math.min(max, parsed))
  }
  return next
}

export function useTelegramSettings() {
  const { success, error: notifyError } = useNotifications()
  const [settings, setSettings] = useState<TelegramSettings | null>(null)
  const [adminNotify, setAdminNotify] = useState<AdminNotifySettings | null>(null)
  const [botToken, setBotToken] = useState('')
  const [botUsername, setBotUsername] = useState('')
  const [authMaxAge, setAuthMaxAge] = useState('300')
  const [authMethod, setAuthMethod] = useState<TelegramAuthMethod>('legacy')
  const [oidcClientId, setOidcClientId] = useState('')
  const [oidcClientSecret, setOidcClientSecret] = useState('')
  const [chatIds, setChatIds] = useState<string[]>([])
  const [notifyRecipientIds, setNotifyRecipientIdsState] = useState<number[]>([])
  const [notifyRecipientsAll, setNotifyRecipientsAll] = useState(false)
  const [notifyEnabled, setNotifyEnabled] = useState(false)
  const [notifyOnBackup, setNotifyOnBackup] = useState(false)
  const [interactiveEnabled, setInteractiveEnabled] = useState(false)
  const [eventToggles, setEventToggles] = useState<Record<string, boolean>>({})
  const [acceptAccessRequests, setAcceptAccessRequests] = useState(false)
  const [pendingRequestCap, setPendingRequestCap] = useState(50)
  const [nodeOfflineGraceMinutes, setNodeOfflineGraceMinutes] = useState('3')
  const [userReminders, setUserReminders] = useState<ReminderForm | null>(null)
  const [saving, setSaving] = useState(false)
  const [savingInteractive, setSavingInteractive] = useState(false)
  const [savingAccessRequests, setSavingAccessRequests] = useState(false)
  const [savingNotify, setSavingNotify] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [testing, setTesting] = useState(false)
  const [testingNotify, setTestingNotify] = useState(false)
  const [testingNotifyEvent, setTestingNotifyEvent] = useState<string | null>(null)
  const [testingNocReport, setTestingNocReport] = useState<'daily' | 'weekly' | 'image' | null>(null)
  const [registeringWebhook, setRegisteringWebhook] = useState(false)
  const [deletingWebhook, setDeletingWebhook] = useState(false)
  const [linkedAdmins, setLinkedAdmins] = useState<TelegramLinkedUser[]>([])
  const [linkedAccounts, setLinkedAccounts] = useState<TelegramLinkedUser[]>([])
  const [linkedUsersLoaded, setLinkedUsersLoaded] = useState(false)
  const [linkedUsersError, setLinkedUsersError] = useState<string | null>(null)
  const [unlinkingUserId, setUnlinkingUserId] = useState<number | null>(null)

  const applyUsers = useCallback((users: TelegramLinkedUser[]) => {
    const linked = users.filter((user) => Boolean(user.telegram_id?.trim()))
    setLinkedAccounts(linked)
    setLinkedAdmins(linked.filter((user) => user.role === 'admin'))
  }, [])

  const applyBotForm = useCallback((tg: TelegramSettings) => {
    setBotUsername(tg.bot_username)
    setAuthMaxAge(String(tg.auth_max_age_seconds || 300))
    setAuthMethod(normalizeAuthMethod(tg.auth_method))
    setOidcClientId(tg.oidc_client_id || '')
    setInteractiveEnabled(tg.interactive_enabled)
    setAcceptAccessRequests(Boolean(tg.accept_access_requests))
    setPendingRequestCap(tg.pending_request_cap ?? 50)
  }, [])

  const applyDeliveryForm = useCallback((tg: TelegramSettings) => {
    setChatIds(savedChatIds(tg))
    setNotifyEnabled(tg.notify_enabled)
    setNotifyOnBackup(tg.notify_on_backup)
  }, [])

  const applyNotifyForm = useCallback((notify: AdminNotifySettings) => {
    setAdminNotify(notify)
    setNotifyRecipientsAll(Boolean(notify.recipient_user_ids_all))
    setNotifyRecipientIdsState(notify.recipient_user_ids ?? [])
    setEventToggles(Object.fromEntries(notify.events.map((e) => [e.key, e.enabled])))
    setNodeOfflineGraceMinutes(graceSecondsToMinutes(notify.node_offline_grace_seconds))
    setUserReminders(reminderForm(notify.user_reminders))
  }, [])

  /** Только список администраторов: набранные настройки не трогаются. */
  const loadUsers = useCallback(async () => {
    try {
      applyUsers(await getTelegramLinkedUsers())
      setLinkedUsersError(null)
      setLinkedUsersLoaded(true)
    } catch (err) {
      setLinkedUsersError(
        err instanceof ApiError ? err.message : 'Не удалось загрузить список администраторов',
      )
    }
  }, [applyUsers])

  const [revision, reset] = useState(0)
  const [relayDraft, setRelayDraft] = useState(false)
  const [limitDraft, setLimitDraft] = useState(false)
  const loadSettings = useCallback(
    async (options: { keepBotForm?: boolean } = {}) => {
      const [tgResult, notifyResult] = await Promise.allSettled([
        getTelegramSettings(),
        getAdminNotifySettings(),
      ])
      if (tgResult.status === 'fulfilled') {
        setSettings(tgResult.value)
        if (!options.keepBotForm) {
          applyBotForm(tgResult.value)
          setBotToken('')
          setOidcClientSecret('')
          setRelayDraft(false)
          setLimitDraft(false)
          reset((r) => r + 1)
        }
        applyDeliveryForm(tgResult.value)
      }
      if (notifyResult.status === 'fulfilled') applyNotifyForm(notifyResult.value)
      const failed = [tgResult, notifyResult].find((result) => result.status === 'rejected')
      if (failed?.status === 'rejected') {
        const message = failed.reason instanceof ApiError ? failed.reason.message : 'Ошибка загрузки'
        setLoadError(message)
        notifyError(message)
      }
    },
    [applyBotForm, applyDeliveryForm, applyNotifyForm, notifyError],
  )

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      await Promise.all([loadSettings(), loadUsers()])
    } finally {
      setLoading(false)
    }
  }, [loadSettings, loadUsers])

  useEffect(() => {
    void load()
  }, [load])

  const loginConfigured = Boolean(settings?.login_ready)
  const oidcLoginReady = Boolean(
    settings?.auth_method === 'oidc' && settings?.oidc_client_id && settings?.oidc_client_secret_set,
  )
  const legacyLoginReady = Boolean(
    settings?.auth_method === 'legacy' &&
      settings?.legacy_login_enabled &&
      settings?.bot_token_set &&
      settings?.bot_username,
  )
  const miniAppReady = Boolean(settings?.bot_token_set && settings?.bot_username?.trim())
  const botConfigured = Boolean(settings?.bot_token_set && settings?.bot_username?.trim())
  const webhookReady = Boolean(settings?.webhook_registered)
  const relayEnabled = Boolean(settings?.relay_node_ids.length)
  const relayError = relayEnabled ? (settings?.relay_last_error ?? '') : ''
  // Через узел панель сама опрашивает Telegram (getUpdates), webhook при этом не регистрируется.
  const commandsConnected = webhookReady || relayEnabled
  const commandsReady = commandsConnected && !relayError
  const notifyEventsEnabled = useMemo(
    () => Object.values(eventToggles).filter(Boolean).length,
    [eventToggles],
  )
  const linkedAdminIds = useMemo(
    () => (linkedUsersLoaded ? linkedAdmins.map((admin) => admin.id) : null),
    [linkedAdmins, linkedUsersLoaded],
  )
  const recipientsAll = notifyRecipientsAll
  const notifyRecipients = notifyRecipientsSummary(notifyRecipientIds, linkedAdminIds, notifyRecipientsAll)
  const hasNotifyRecipients = notifyRecipients.hasRecipients
  const notifyAllAdmins = notifyRecipients.usesAllAdmins
  const hasBackupRecipients = chatIds.length > 0
  const setNotifyRecipientIds = useCallback((ids: number[] | ((prev: number[]) => number[])) => {
    setNotifyRecipientsAll(false)
    setNotifyRecipientIdsState(ids)
  }, [])
  const selectAllNotifyRecipients = useCallback(() => {
    setNotifyRecipientIdsState([])
    setNotifyRecipientsAll(true)
  }, [])
  const savedReminders = adminNotify?.user_reminders
  const remindersChanged = Boolean(
    savedReminders &&
      userReminders &&
      REMINDER_KEYS.some((key) => userReminders[key].trim() !== String(savedReminders[key])),
  )
  const notifySettingsDirty = useMemo(() => {
    if (!adminNotify) return false
    const savedAll = Boolean(adminNotify.recipient_user_ids_all)
    if (notifyRecipientsAll !== savedAll) return true
    if (!savedAll && !sameIdSet(notifyRecipientIds, adminNotify.recipient_user_ids ?? [])) return true
    const savedEvents = new Map((adminNotify.events ?? []).map((item) => [item.key, Boolean(item.enabled)]))
    for (const [key, saved] of savedEvents) {
      if (Boolean(eventToggles[key]) !== saved) return true
    }
    if (remindersChanged) return true
    return nodeOfflineGraceMinutes.trim() !== graceSecondsToMinutes(adminNotify.node_offline_grace_seconds)
  }, [adminNotify, notifyRecipientsAll, notifyRecipientIds, eventToggles, nodeOfflineGraceMinutes, remindersChanged])
  const dirty = {
    miniapp: false,
    relay: relayDraft,
    interactive:
      relayDraft || limitDraft || !!(settings && pendingRequestCap !== (settings.pending_request_cap ?? 50)),
    bot: !!(
      settings &&
      (botToken ||
        oidcClientSecret ||
        botUsername !== settings.bot_username ||
        authMethod !== normalizeAuthMethod(settings.auth_method) ||
        oidcClientId !== (settings.oidc_client_id || '') ||
        authMaxAge !== String(settings.auth_max_age_seconds || 300))
    ),
    notify: !!(
      settings &&
      (notifySettingsDirty ||
        notifyEnabled !== settings.notify_enabled ||
        notifyOnBackup !== settings.notify_on_backup ||
        JSON.stringify(chatIds) !== JSON.stringify(savedChatIds(settings)))
    ),
  }
  const hasUnsavedChanges = dirty.bot || dirty.interactive || dirty.notify
  // Карточки и предупреждения показывают то, что уже действует, а не выбранное в форме.
  const savedNotifyEnabled = Boolean(settings?.notify_enabled)
  const savedNotifyOnBackup = Boolean(settings?.notify_on_backup)
  useUnsavedGuard(hasUnsavedChanges)
  const notifyTestBlocked = useCallback(() => {
    if (!dirty.notify) return false
    notifyError('Сначала сохраните настройки уведомлений — тест отправится сохранённым получателям')
    return true
  }, [dirty.notify, notifyError])

  const handleSaveBot = async (e: FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      const maxAge = Number.parseInt(authMaxAge, 10)
      const updated = await updateTelegramSettings({
        bot_token: botToken || undefined,
        bot_username: botUsername.trim() || undefined,
        auth_method: authMethod,
        auth_max_age_seconds: authMethod === 'legacy' && Number.isFinite(maxAge) ? maxAge : undefined,
        oidc_client_id: authMethod === 'oidc' ? oidcClientId.trim() || undefined : undefined,
        oidc_client_secret: authMethod === 'oidc' && oidcClientSecret ? oidcClientSecret : undefined,
      })
      setSettings(updated)
      setBotUsername(updated.bot_username)
      setAuthMaxAge(String(updated.auth_max_age_seconds))
      setAuthMethod(normalizeAuthMethod(updated.auth_method))
      setOidcClientId(updated.oidc_client_id || '')
      setOidcClientSecret('')
      setBotToken('')
      if (updated.webhook_error) notifyError(updated.webhook_error)
      else success('Настройки бота сохранены')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSaving(false)
    }
  }

  const handleCopyMiniAppUrl = async () => {
    const url = settings?.mini_app_url
    if (!url) return
    try {
      const ok = await copyText(url)
      if (ok) success('Ссылка Mini App скопирована')
      else notifyError('Не удалось скопировать ссылку')
    } catch {
      notifyError('Не удалось скопировать ссылку')
    }
  }

  const handleSaveAdminNotify = async (e: FormEvent) => {
    e.preventDefault()
    setSavingNotify(true)
    try {
      const graceMinutes = Math.max(1, Math.min(1440, Number.parseInt(nodeOfflineGraceMinutes, 10) || 3))
      const graceChanged =
        !adminNotify ||
        nodeOfflineGraceMinutes.trim() !== graceSecondsToMinutes(adminNotify.node_offline_grace_seconds)
      const serverChatIds = settings ? savedChatIds(settings) : []
      const tgPatch: Parameters<typeof updateTelegramSettings>[0] = {}
      if (!settings || notifyEnabled !== settings.notify_enabled) {
        tgPatch.notify_enabled = notifyEnabled
      }
      if (!settings || notifyOnBackup !== settings.notify_on_backup) {
        tgPatch.notify_on_backup = notifyOnBackup
      }
      if (
        serverChatIds.length !== chatIds.length ||
        serverChatIds.some((id, index) => id !== chatIds[index])
      ) {
        tgPatch.chat_ids = chatIds
      }
      const tgChanged = Object.keys(tgPatch).length > 0
      const [updated, updatedTgResult] = await Promise.all([
        updateAdminNotifySettings({
          recipient_user_ids: notifyRecipientsAll ? [] : notifyRecipientIds,
          recipient_user_ids_all: notifyRecipientsAll,
          events: eventToggles,
          ...(graceChanged ? { node_offline_grace_seconds: graceMinutes * 60 } : {}),
          ...(remindersChanged && userReminders && savedReminders
            ? { user_reminders: parseReminderForm(userReminders, savedReminders) }
            : {}),
        }),
        tgChanged ? updateTelegramSettings(tgPatch) : Promise.resolve(settings),
      ])
      const updatedTg = updatedTgResult ?? settings
      if (updatedTg) {
        setSettings(updatedTg)
        applyDeliveryForm(updatedTg)
      }
      applyNotifyForm(updated)
      success('Настройки уведомлений сохранены')
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Ошибка сохранения'
      // Два независимых PATCH: первый мог примениться. Перечитываем фактическое состояние,
      // чтобы UI не показывал желаемое вместо сохранённого. Вкладка бота не сохранялась — её не трогаем.
      await loadSettings({ keepBotForm: true })
      notifyError(`${message}. Часть настроек могла сохраниться — показано состояние с сервера`)
    } finally {
      setSavingNotify(false)
    }
  }

  const handleSaveInteractive = async (enabled: boolean) => {
    setSavingInteractive(true)
    try {
      const updated = await updateTelegramSettings({ interactive_enabled: enabled })
      setSettings(updated)
      setInteractiveEnabled(updated.interactive_enabled)
      success(enabled ? 'Интерактивный бот включён' : 'Интерактивный бот выключен')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
      setInteractiveEnabled(settings?.interactive_enabled ?? false)
    } finally {
      setSavingInteractive(false)
    }
  }

  const handleSaveAcceptRequests = async (enabled: boolean) => {
    setSavingAccessRequests(true)
    try {
      const updated = await updateTelegramSettings({ accept_access_requests: enabled })
      setSettings(updated)
      setAcceptAccessRequests(Boolean(updated.accept_access_requests))
      success(enabled ? 'Приём заявок включён' : 'Приём заявок выключен')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
      setAcceptAccessRequests(Boolean(settings?.accept_access_requests))
    } finally {
      setSavingAccessRequests(false)
    }
  }

  const handleSavePendingRequestCap = async (value: number) => {
    if (value === (settings?.pending_request_cap ?? 50)) return
    setSavingAccessRequests(true)
    try {
      const updated = await updateTelegramSettings({ pending_request_cap: value })
      setSettings(updated)
      setPendingRequestCap(updated.pending_request_cap ?? 50)
      success('Лимит ожидающих заявок сохранён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
      setPendingRequestCap(settings?.pending_request_cap ?? 50)
    } finally {
      setSavingAccessRequests(false)
    }
  }

  const handleRegisterWebhook = async () => {
    setRegisteringWebhook(true)
    try {
      const updated = await registerTelegramWebhook()
      setSettings(updated)
      success('Webhook зарегистрирован')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось подключить бота к панели')
    } finally {
      setRegisteringWebhook(false)
    }
  }

  const handleDeleteWebhook = async () => {
    setDeletingWebhook(true)
    try {
      const updated = await deleteTelegramWebhook()
      setSettings(updated)
      success('Webhook удалён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось отключить бота от панели')
    } finally {
      setDeletingWebhook(false)
    }
  }

  const handleUnlinkTelegram = async (user: TelegramLinkedUser) => {
    setUnlinkingUserId(user.id)
    try {
      await updateUser(user.id, { telegram_id: '' })
      const tgId = user.telegram_id?.trim()
      setLinkedAccounts((prev) => prev.filter((item) => item.id !== user.id))
      setLinkedAdmins((prev) => prev.filter((item) => item.id !== user.id))
      setNotifyRecipientIdsState((prev) => prev.filter((id) => id !== user.id))
      if (tgId) {
        setChatIds((prev) => prev.filter((id) => id !== tgId))
      }
      success(`Telegram отвязан от ${user.username}`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось отвязать Telegram')
    } finally {
      setUnlinkingUserId(null)
    }
  }

  const handleTest = async () => {
    setTesting(true)
    try {
      await testTelegram()
      success('Тестовое сообщение отправлено получателям бэкапов')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки')
    } finally {
      setTesting(false)
    }
  }

  const handleTestAdminNotify = async () => {
    if (notifyTestBlocked()) return
    setTestingNotify(true)
    try {
      const result = await testAdminNotify()
      success(result.message || 'Тестовое уведомление отправлено выбранным получателям')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки')
    } finally {
      setTestingNotify(false)
    }
  }

  const handleTestNotifyEvent = async (eventKey: string) => {
    if (notifyTestBlocked()) return
    setTestingNotifyEvent(eventKey)
    try {
      const result = await testAdminNotifyEvent(eventKey)
      success(result.message || 'Пример уведомления отправлен')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки')
    } finally {
      setTestingNotifyEvent(null)
    }
  }

  const handleTestNocReport = async (period: 'daily' | 'weekly') => {
    if (notifyTestBlocked()) return
    setTestingNocReport(period)
    try {
      const result = await testNocReportPreview(period)
      success(result.message || 'NOC сводка отправлена выбранным получателям')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки')
    } finally {
      setTestingNocReport(null)
    }
  }

  const handleTestNocWeeklyImage = async () => {
    if (notifyTestBlocked()) return
    setTestingNocReport('image')
    try {
      const result = await testNocWeeklyImagePreview()
      success(result.message || 'NOC weekly изображение отправлено выбранным получателям')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка отправки изображения')
    } finally {
      setTestingNocReport(null)
    }
  }

  return {
    settings,
    setSettings,
    adminNotify,
    botToken,
    setBotToken,
    botUsername,
    setBotUsername,
    authMaxAge,
    setAuthMaxAge,
    authMethod,
    setAuthMethod,
    oidcClientId,
    setOidcClientId,
    oidcClientSecret,
    setOidcClientSecret,
    chatIds,
    setChatIds,
    notifyRecipientIds,
    setNotifyRecipientIds,
    selectAllNotifyRecipients,
    recipientsAll,
    setNotifyRecipientsAll,
    notifySettingsDirty,
    hasNotifyRecipients,
    notifyAllAdmins,
    hasBackupRecipients,
    notifyEnabled,
    setNotifyEnabled,
    notifyOnBackup,
    setNotifyOnBackup,
    interactiveEnabled,
    eventToggles,
    setEventToggles,
    nodeOfflineGraceMinutes,
    userReminders,
    setUserReminders,
    setNodeOfflineGraceMinutes,
    saving,
    savingInteractive,
    savingNotify,
    loading,
    testing,
    testingNotify,
    testingNotifyEvent,
    testingNocReport,
    registeringWebhook,
    deletingWebhook,
    linkedAdmins,
    linkedAccounts,
    linkedUsersError,
    unlinkingUserId,
    acceptAccessRequests,
    setAcceptAccessRequests,
    pendingRequestCap,
    setPendingRequestCap,
    savingAccessRequests,
    loadError,
    handleSaveAcceptRequests,
    handleSavePendingRequestCap,
    load,
    loadUsers,
    hasUnsavedChanges,
    dirty,
    resetDelivery: () => {
      if (settings) applyDeliveryForm(settings)
      if (adminNotify) applyNotifyForm(adminNotify)
    },
    revision,
    setRelayDraft,
    setLimitDraft,
    savedNotifyEnabled,
    savedNotifyOnBackup,
    loginConfigured,
    oidcLoginReady,
    legacyLoginReady,
    miniAppReady,
    botConfigured,
    webhookReady,
    relayEnabled,
    relayError,
    commandsConnected,
    commandsReady,
    notifyEventsEnabled,
    handleSaveBot,
    handleCopyMiniAppUrl,
    handleSaveAdminNotify,
    handleSaveInteractive,
    handleRegisterWebhook,
    handleDeleteWebhook,
    handleUnlinkTelegram,
    handleTest,
    handleTestAdminNotify,
    handleTestNotifyEvent,
    handleTestNocReport,
    handleTestNocWeeklyImage,
  }
}

export type TelegramSettingsHook = ReturnType<typeof useTelegramSettings>
