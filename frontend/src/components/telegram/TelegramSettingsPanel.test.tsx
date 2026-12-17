// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramSettingsPanel from './TelegramSettingsPanel'
import type { TelegramSettingsHook } from './useTelegramSettings'
import type { AdminNotifyEventItem, AdminNotifyGroupInfo, TelegramLinkedUser } from '@/types'

const group = (id: string, title: string, keys: string[]): AdminNotifyGroupInfo => ({
  group: id,
  title,
  icon: '•',
  keys,
})

const event = (key: string, label: string): AdminNotifyEventItem => ({
  key,
  label,
  enabled: true,
})

const admin: TelegramLinkedUser = {
  id: 1,
  username: 'root',
  role: 'admin',
  telegram_id: '1001',
}

const groups = [
  group('reminders', 'Напоминания', ['cert_expiry_reminder']),
  group('owner_reminders', 'Мои напоминания', ['user_cert_expiry_reminder']),
  group('nodes_ha', 'Узлы и HA', ['node_offline']),
]

const events = [
  event('cert_expiry_reminder', 'Срок сертификата'),
  event('user_cert_expiry_reminder', 'Сертификат пользователя'),
  event('node_offline', 'Узел недоступен'),
]

function panelStub(): TelegramSettingsHook {
  return {
    loading: false,
    settings: null,
    adminNotify: {
      bot_token_set: true,
      groups,
      events,
      eventsLength: events.length,
    },
    savingNotify: false,
    testingNotify: false,
    testingNotifyEvent: null,
    testingNocReport: null,
    notifyEnabled: true,
    setNotifyEnabled: vi.fn(),
    notifyOnBackup: false,
    setNotifyOnBackup: vi.fn(),
    notifyEventsEnabled: 3,
    hasNotifyRecipients: true,
    linkedAdmins: [admin],
    notifyRecipientIds: [],
    setNotifyRecipientIds: vi.fn(),
    recipientsAll: true,
    chatIds: [],
    setChatIds: vi.fn(),
    linkedUsersError: null,
    load: vi.fn(),
    eventToggles: {
      cert_expiry_reminder: true,
      user_cert_expiry_reminder: true,
      node_offline: true,
    },
    setEventToggles: vi.fn(),
    nodeOfflineGraceMinutes: '3',
    setNodeOfflineGraceMinutes: vi.fn(),
    handleSaveAdminNotify: vi.fn(),
    handleTestAdminNotify: vi.fn(),
    handleTestNotifyEvent: vi.fn(),
    handleTestNocReport: vi.fn(),
    handleTestNocWeeklyImage: vi.fn(),
  } as unknown as TelegramSettingsHook
}

function renderPanel(activeTab: 'notify' | 'miniapp' = 'notify', overrides: Record<string, unknown> = {}) {
  render(
    <MemoryRouter>
      <TelegramSettingsPanel tg={{ ...panelStub(), ...overrides } as unknown as TelegramSettingsHook} activeTab={activeTab} />
    </MemoryRouter>,
  )
}

afterEach(cleanup)

describe('TelegramSettingsPanel: уведомления', () => {
  it('разделяет подписи групп напоминаний владельцу и пользователей', () => {
    renderPanel()
    expect(screen.getByText('Личные напоминания владельцу')).toBeTruthy()
    expect(screen.getByText('Напоминания пользователей')).toBeTruthy()
    expect(screen.queryByText('Мои напоминания')).toBeNull()
  })

  it('не показывает фиксированное «09:00 UTC» и не обещает настройку порога на странице Узлы', () => {
    renderPanel()
    expect(screen.queryByText(/09:00 UTC/)).toBeNull()
    expect(screen.getByText(/по расписанию из профиля/)).toBeTruthy()
    expect(screen.getByText(/Значение также показывается в карточке на странице Узлы/)).toBeTruthy()
    expect(screen.queryByText(/То же значение настраивается/)).toBeNull()
  })

  it('предупреждает о несохранённых получателях и блокирует проверку', () => {
    renderPanel('notify', { notifySettingsDirty: true })

    expect(screen.getByText(/сохраните настройки, чтобы отправить проверочное сообщение/i)).toBeTruthy()
    const button = screen.getByRole('button', { name: 'Проверить — отправить тест' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
  })
})

describe('TelegramSettingsPanel: вкладка приложения', () => {
  it('не требует готовности входа, если токен и username бота сохранены', () => {
    renderPanel('miniapp', {
      settings: {
        mini_app_url: 'https://panel.example/api/tg-mini',
        bot_token_set: true,
        bot_username: 'testbot',
      },
      loginConfigured: false,
      miniAppReady: true,
      botConfigured: true,
    })

    expect(screen.queryByText('Сначала настройте бота')).toBeNull()
    expect(screen.getByDisplayValue('https://panel.example/api/tg-mini')).toBeTruthy()
  })
})
