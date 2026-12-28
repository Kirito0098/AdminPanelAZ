// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramAlerts from './TelegramAlerts'
import type { TelegramSettingsHook } from './useTelegramSettings'
import type { TelegramLinkedUser, TelegramSettings } from '@/types'

function stub(overrides: Partial<TelegramSettingsHook> = {}): TelegramSettingsHook {
  return {
    loading: false,
    loadError: null,
    settings: { bot_token_set: true } as TelegramSettings,
    interactiveEnabled: false,
    commandsConnected: false,
    relayError: '',
    savedNotifyOnBackup: false,
    hasBackupRecipients: false,
    savedNotifyEnabled: true,
    hasNotifyRecipients: true,
    notifyRecipientIds: [],
    linkedAdmins: [],
    selectAllNotifyRecipients: vi.fn(),
    setNotifyRecipientsAll: vi.fn(),
    setNotifyRecipientIds: vi.fn(),
    linkedUsersError: null,
    load: vi.fn(),
    ...overrides,
  } as unknown as TelegramSettingsHook
}

function renderAlerts(tg: TelegramSettingsHook) {
  render(
    <MemoryRouter>
      <TelegramAlerts tg={tg} />
    </MemoryRouter>,
  )
}

afterEach(cleanup)

describe('TelegramAlerts: ошибки загрузки', () => {
  it('показывает предупреждение вместо пустого блока при ошибке настроек Telegram', () => {
    renderAlerts(stub({ settings: null, loadError: 'Сервер недоступен' }))
    expect(screen.getByText('Не удалось проверить состояние Telegram-уведомлений')).toBeTruthy()
    expect(screen.getByText('Сервер недоступен')).toBeTruthy()
  })

  it('при ошибке списка админов не пишет «получателей нет» и даёт повтор', () => {
    const loadUsers = vi.fn()
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        linkedUsersError: 'Нет связи со списком пользователей',
        loadUsers,
      }),
    )

    expect(screen.getByText('Не удалось загрузить список администраторов')).toBeTruthy()
    expect(screen.queryByText('Уведомления включены, но получателей нет')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(loadUsers).toHaveBeenCalledTimes(1)
  })

  it('выбранные отвязанные получатели: предупреждает и переводит на «всем привязанным»', () => {
    const selectAllNotifyRecipients = vi.fn()
    const linkedAdmins = [{ id: 1, username: 'root', role: 'admin', telegram_id: '1001' }] as TelegramLinkedUser[]
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        notifyRecipientIds: [99],
        linkedAdmins,
        selectAllNotifyRecipients,
      }),
    )

    expect(screen.getByText('Выбранные получатели отвязаны от Telegram')).toBeTruthy()
    expect(screen.queryByText('Уведомления включены, но получателей нет')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Сбросить выбор' }))
    expect(selectAllNotifyRecipients).toHaveBeenCalledTimes(1)
  })

  it('пустой явный список при привязанных администраторах объясняет, что уведомления никому не идут', () => {
    const linkedAdmins = [{ id: 1, username: 'root', role: 'admin', telegram_id: '1001' }] as TelegramLinkedUser[]
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        notifyRecipientIds: [],
        linkedAdmins,
      }),
    )

    expect(screen.getByText('Получатели не выбраны')).toBeTruthy()
    expect(screen.queryByText(/Ни у одного администратора не указан Telegram ID/)).toBeNull()
  })

  it('без привязанных администраторов показывает отсутствие Telegram ID', () => {
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        notifyRecipientIds: [],
        linkedAdmins: [],
      }),
    )

    expect(screen.getByText('Уведомления включены, но получателей нет')).toBeTruthy()
    expect(screen.getByText(/Ни у одного администратора не указан Telegram ID/)).toBeTruthy()
  })
})
