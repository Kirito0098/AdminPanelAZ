// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FormEvent } from 'react'
import { useTelegramSettings } from './useTelegramSettings'
import type { AdminNotifySettings, TelegramLinkedUser, TelegramSettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  deleteTelegramWebhook: vi.fn(),
  getAdminNotifySettings: vi.fn(),
  getTelegramLinkedUsers: vi.fn(),
  getTelegramSettings: vi.fn(),
  registerTelegramWebhook: vi.fn(),
  testAdminNotify: vi.fn(),
  testAdminNotifyEvent: vi.fn(),
  testNocReportPreview: vi.fn(),
  testNocWeeklyImagePreview: vi.fn(),
  testTelegram: vi.fn(),
  updateAdminNotifySettings: vi.fn(),
  updateTelegramSettings: vi.fn(),
  updateUser: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

function makeSettings(overrides: Partial<TelegramSettings> = {}): TelegramSettings {
  return {
    bot_token_set: true,
    bot_username: 'testbot',
    auth_max_age_seconds: 300,
    mini_app_url: '',
    chat_id: '',
    chat_ids: ['100'],
    notify_enabled: true,
    notify_on_backup: false,
    interactive_enabled: false,
    webhook_registered: false,
    webhook_secret_set: false,
    webhook_set_at: '',
    oidc_enabled: false,
    oidc_client_id: '',
    oidc_client_secret_set: false,
    oidc_callback_url: '',
    oidc_trusted_origin: '',
    legacy_login_enabled: false,
    auth_method: 'legacy',
    login_ready: false,
    bot_command_rate_max: 20,
    bot_command_rate_window_seconds: 60,
    bot_command_rate_limit_enabled: false,
    relay_node_ids: [],
    relay_nodes: [],
    relay_last_ok_at: '',
    relay_last_error: '',
    relay_last_node: '',
    relay_check: [],
    accept_access_requests: false,
    pending_request_cap: 50,
    ...overrides,
  } as TelegramSettings
}

function makeNotify(overrides: Partial<AdminNotifySettings> = {}): AdminNotifySettings {
  return {
    telegram_id: '',
    recipient_user_ids: [],
    recipient_user_ids_all: true,
    notify_enabled: true,
    bot_token_set: true,
    events: [{ key: 'login_success', label: 'Вход', enabled: true }],
    groups: [],
    node_offline_grace_seconds: 180,
    ...overrides,
  } as AdminNotifySettings
}

const linkedAdmin: TelegramLinkedUser = {
  id: 1,
  username: 'root',
  role: 'admin',
  telegram_id: '1001',
}

beforeEach(() => {
  api.getTelegramSettings.mockResolvedValue(makeSettings())
  api.getAdminNotifySettings.mockResolvedValue(makeNotify())
  api.getTelegramLinkedUsers.mockResolvedValue([linkedAdmin])
  api.updateAdminNotifySettings.mockImplementation(async () => makeNotify())
  api.updateTelegramSettings.mockImplementation(async (data: Partial<TelegramSettings>) =>
    makeSettings(data),
  )
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('useTelegramSettings: сбой списка администраторов', () => {
  it('не проглатывает ошибку, сохраняет настройки и восстанавливается по повтору', async () => {
    api.getTelegramLinkedUsers.mockRejectedValueOnce(new api.ApiError('Список недоступен'))
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.linkedUsersError).toBe('Список недоступен')
    expect(result.current.loadError).toBeNull()
    expect(result.current.settings).not.toBeNull()

    act(() => {
      void result.current.load()
    })
    await waitFor(() => expect(result.current.linkedAdmins).toHaveLength(1))
    expect(result.current.linkedUsersError).toBeNull()

    api.getTelegramLinkedUsers.mockRejectedValueOnce(new api.ApiError('Снова недоступен'))
    act(() => {
      void result.current.load()
    })
    await waitFor(() => expect(result.current.linkedUsersError).toBe('Снова недоступен'))
    expect(result.current.linkedAdmins).toHaveLength(1)
  })
})

describe('useTelegramSettings: пустой список получателей', () => {
  it('пустой список — никому, а «всем» — только явный переключатель', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.recipientsAll).toBe(false)
    expect(result.current.notifyAllAdmins).toBe(false)
    expect(result.current.hasNotifyRecipients).toBe(true)

    act(() => result.current.setNotifyRecipientIds([]))
    expect(result.current.recipientsAll).toBe(false)
    expect(result.current.notifyAllAdmins).toBe(false)
    expect(result.current.hasNotifyRecipients).toBe(false)

    act(() => result.current.setNotifyRecipientsAll(true))
    expect(result.current.recipientsAll).toBe(true)
    expect(result.current.notifyAllAdmins).toBe(true)
    expect(result.current.hasNotifyRecipients).toBe(true)
  })
})

describe('useTelegramSettings: устаревшие получатели', () => {
  it('не считает получателями ID отвязанного администратора', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [99], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.recipientsAll).toBe(false)
    expect(result.current.notifyAllAdmins).toBe(false)
    expect(result.current.hasNotifyRecipients).toBe(false)
  })

  it('считает получателей по пересечению с привязанными администраторами', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1, 99], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.recipientsAll).toBe(false)
    expect(result.current.notifyAllAdmins).toBe(false)
    expect(result.current.hasNotifyRecipients).toBe(true)
  })

  it('переключатель «всем» включает рассылку всем привязанным администраторам', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [99], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.hasNotifyRecipients).toBe(false)

    act(() => result.current.setNotifyRecipientsAll(true))
    expect(result.current.recipientsAll).toBe(true)
    expect(result.current.notifyAllAdmins).toBe(true)
    expect(result.current.hasNotifyRecipients).toBe(true)
  })

  it('при недоступном списке администраторов не сбрасывает непустой список получателей в «никому»', async () => {
    api.getTelegramLinkedUsers.mockRejectedValueOnce(new api.ApiError('Список недоступен'))
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.linkedUsersError).toBe('Список недоступен')
    expect(result.current.hasNotifyRecipients).toBe(true)
    expect(result.current.notifyAllAdmins).toBe(false)
  })
})

describe('useTelegramSettings: отвязка Telegram', () => {
  const secondAdmin: TelegramLinkedUser = {
    id: 2,
    username: 'ops',
    role: 'admin',
    telegram_id: '1002',
  }

  it('не выключает режим «Всем привязанным администраторам» при отвязке администратора', async () => {
    api.getTelegramLinkedUsers.mockResolvedValue([linkedAdmin, secondAdmin])
    api.updateUser.mockResolvedValue({})
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.recipientsAll).toBe(true)

    await act(async () => {
      await result.current.handleUnlinkTelegram(linkedAdmin)
    })

    expect(result.current.recipientsAll).toBe(true)
    expect(result.current.notifyAllAdmins).toBe(true)
    expect(result.current.hasNotifyRecipients).toBe(true)

    await act(async () => {
      await result.current.handleSaveAdminNotify({ preventDefault: () => {} } as unknown as FormEvent)
    })
    expect(api.updateAdminNotifySettings).toHaveBeenCalledWith(
      expect.objectContaining({ recipient_user_ids: [], recipient_user_ids_all: true }),
    )
  })

  it('в явном режиме убирает отвязанного администратора из получателей', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1, 2], recipient_user_ids_all: false }),
    )
    api.getTelegramLinkedUsers.mockResolvedValue([linkedAdmin, secondAdmin])
    api.updateUser.mockResolvedValue({})
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))

    await act(async () => {
      await result.current.handleUnlinkTelegram(linkedAdmin)
    })

    expect(result.current.recipientsAll).toBe(false)
    expect(result.current.notifyRecipientIds).toEqual([2])
  })
})

describe('useTelegramSettings: готовность Mini App и бота', () => {
  it('miniAppReady требует и токен, и username, а не только mini_app_url', async () => {
    api.getTelegramSettings.mockResolvedValue(
      makeSettings({
        bot_token_set: false,
        bot_username: 'testbot',
        mini_app_url: 'https://panel.example/api/tg-mini',
      }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.miniAppReady).toBe(false)
    expect(result.current.botConfigured).toBe(false)
  })

  it('miniAppReady и botConfigured включаются при сохранённых токене и username', async () => {
    api.getTelegramSettings.mockResolvedValue(
      makeSettings({
        bot_token_set: true,
        bot_username: 'testbot',
        auth_method: 'none',
        login_ready: false,
        mini_app_url: 'https://panel.example/api/tg-mini',
      }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.miniAppReady).toBe(true)
    expect(result.current.botConfigured).toBe(true)
  })
})

describe('useTelegramSettings: сброс выбора получателей', () => {
  it('selectAllNotifyRecipients очищает список и включает режим «всем»', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [99], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.hasNotifyRecipients).toBe(false)

    act(() => result.current.selectAllNotifyRecipients())

    expect(result.current.recipientsAll).toBe(true)
    expect(result.current.notifyRecipientIds).toEqual([])
    expect(result.current.hasNotifyRecipients).toBe(true)
  })
})

describe('useTelegramSettings: тесты уведомлений по сохранённым настройкам', () => {
  it('не отправляет тест при несохранённом списке получателей', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1], recipient_user_ids_all: false }),
    )
    api.testAdminNotify.mockResolvedValue({ message: 'Тестовое сообщение отправлено (1 из 1)' })
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.notifySettingsDirty).toBe(false)

    act(() => result.current.setNotifyRecipientIds([2]))
    expect(result.current.notifySettingsDirty).toBe(true)

    await act(async () => {
      await result.current.handleTestAdminNotify()
    })

    expect(api.testAdminNotify).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
  })

  it('не отправляет пример события при несохранённых событиях', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1], recipient_user_ids_all: false }),
    )
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    act(() => result.current.setEventToggles((prev) => ({ ...prev, login_success: false })))
    expect(result.current.notifySettingsDirty).toBe(true)

    await act(async () => {
      await result.current.handleTestNotifyEvent('login_success')
    })

    expect(api.testAdminNotifyEvent).not.toHaveBeenCalled()
    expect(notif.error).toHaveBeenCalled()
  })

  it('показывает в тосте серверный результат отправки теста', async () => {
    api.getAdminNotifySettings.mockResolvedValue(
      makeNotify({ recipient_user_ids: [1], recipient_user_ids_all: false }),
    )
    api.testAdminNotify.mockResolvedValue({ message: 'Тестовое сообщение отправлено (1 из 1)' })
    const { result } = renderHook(() => useTelegramSettings())

    await waitFor(() => expect(result.current.loading).toBe(false))
    await act(async () => {
      await result.current.handleTestAdminNotify()
    })

    expect(api.testAdminNotify).toHaveBeenCalledTimes(1)
    expect(notif.success).toHaveBeenCalledWith('Тестовое сообщение отправлено (1 из 1)')
  })
})

describe('useTelegramSettings: сохранение уведомлений', () => {
  it('не отправляет PATCH Telegram-авторизации, если менялись только подписки', async () => {
    const { result } = renderHook(() => useTelegramSettings())
    await waitFor(() => expect(result.current.loading).toBe(false))

    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })
    expect(api.updateAdminNotifySettings).toHaveBeenCalledTimes(1)
    expect(api.updateTelegramSettings).not.toHaveBeenCalled()

    act(() => result.current.setNotifyEnabled(false))
    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })
    expect(api.updateTelegramSettings).toHaveBeenCalledWith({ notify_enabled: false })
  })

  it('не перезаписывает порог offline в секундах, если поле не редактировали', async () => {
    api.getAdminNotifySettings.mockResolvedValue(makeNotify({ node_offline_grace_seconds: 90 }))
    const { result } = renderHook(() => useTelegramSettings())
    await waitFor(() => expect(result.current.loading).toBe(false))

    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })

    expect(api.updateAdminNotifySettings.mock.calls[0][0]).not.toHaveProperty('node_offline_grace_seconds')
  })

  it('отправляет порог offline в секундах, когда его изменили', async () => {
    const { result } = renderHook(() => useTelegramSettings())
    await waitFor(() => expect(result.current.loading).toBe(false))

    act(() => result.current.setNodeOfflineGraceMinutes('5'))
    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })

    expect(api.updateAdminNotifySettings.mock.calls[0][0]).toMatchObject({ node_offline_grace_seconds: 300 })
  })

  it('напоминания: число вне границ прижимается, пустое поле остаётся прежним', async () => {
    const saved = { access_days: 7, cert_days: 7, repeat_days: 1, traffic_percent: 90 }
    api.getAdminNotifySettings.mockResolvedValue(makeNotify({ user_reminders: saved }))
    const { result } = renderHook(() => useTelegramSettings())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.notifySettingsDirty).toBe(false)

    act(() =>
      result.current.setUserReminders({
        access_days: '14',
        cert_days: '',
        repeat_days: '99',
        traffic_percent: '90',
      }),
    )
    expect(result.current.notifySettingsDirty).toBe(true)
    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })

    expect(api.updateAdminNotifySettings.mock.calls[0][0]).toMatchObject({
      user_reminders: { access_days: 14, cert_days: 7, repeat_days: 30, traffic_percent: 90 },
    })
  })

  it('частичный сбой и повтор списка админов не стирают несохранённые поля бота', async () => {
    const { result } = renderHook(() => useTelegramSettings())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.hasUnsavedChanges).toBe(false)

    act(() => result.current.setBotUsername('draft_bot'))
    expect(result.current.hasUnsavedChanges).toBe(true)
    await act(async () => {
      await result.current.loadUsers()
    })
    api.updateAdminNotifySettings.mockRejectedValueOnce(new api.ApiError('Сбой'))
    await act(async () => {
      await result.current.handleSaveAdminNotify({
        preventDefault: () => {},
      } as unknown as FormEvent)
    })

    expect(api.getTelegramSettings).toHaveBeenCalledTimes(2)
    expect(result.current.botUsername).toBe('draft_bot')
  })
})
