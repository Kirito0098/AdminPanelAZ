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
    notifyOnBackup: false,
    hasBackupRecipients: false,
    notifyEnabled: true,
    hasNotifyRecipients: true,
    notifyRecipientIds: [],
    linkedAdmins: [],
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
    const load = vi.fn()
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        linkedUsersError: 'Нет связи со списком пользователей',
        load,
      }),
    )

    expect(screen.getByText('Не удалось загрузить список администраторов')).toBeTruthy()
    expect(screen.queryByText('Уведомления включены, но получателей нет')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('выбранные отвязанные получатели: предупреждает и даёт сбросить выбор', () => {
    const setNotifyRecipientIds = vi.fn()
    const linkedAdmins = [{ id: 1, username: 'root', role: 'admin', telegram_id: '1001' }] as TelegramLinkedUser[]
    renderAlerts(
      stub({
        hasNotifyRecipients: false,
        notifyRecipientIds: [99],
        linkedAdmins,
        setNotifyRecipientIds,
      }),
    )

    expect(screen.getByText('Выбранные получатели отвязаны от Telegram')).toBeTruthy()
    expect(screen.queryByText('Уведомления включены, но получателей нет')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Сбросить выбор' }))
    expect(setNotifyRecipientIds).toHaveBeenCalledWith([])
  })
})
