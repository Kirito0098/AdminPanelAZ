// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramOverviewCards from './TelegramOverviewCards'
import type { TelegramSettingsHook } from './useTelegramSettings'

vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1 } }) }))

function cardsStub(overrides: Record<string, unknown> = {}): TelegramSettingsHook {
  return {
    settings: {
      auth_method: 'legacy',
      bot_token_set: true,
      bot_username: 'testbot',
    },
    botUsername: 'testbot',
    oidcLoginReady: false,
    legacyLoginReady: true,
    loginConfigured: true,
    miniAppReady: true,
    interactiveEnabled: false,
    commandsConnected: false,
    relayEnabled: false,
    relayError: '',
    webhookReady: false,
    notifyEnabled: false,
    notifyEventsEnabled: 0,
    hasNotifyRecipients: false,
    notifyAllAdmins: false,
    adminNotify: { events: [] },
    linkedAccounts: [],
    ...overrides,
  } as unknown as TelegramSettingsHook
}

function renderCards(tg: TelegramSettingsHook) {
  render(
    <MemoryRouter>
      <TelegramOverviewCards tg={tg} onNavigate={vi.fn()} />
    </MemoryRouter>,
  )
}

afterEach(cleanup)

describe('TelegramOverviewCards: готовность Mini App и режим без входа', () => {
  it('не показывает «Готово» для Mini App без настроенного бота', () => {
    renderCards(cardsStub({ miniAppReady: false }))

    expect(screen.getByText('Приложение')).toBeTruthy()
    expect(screen.getByText('Не готово')).toBeTruthy()
    expect(screen.getByText('Сначала настройте бота')).toBeTruthy()
    expect(screen.queryByText('Готово')).toBeNull()
  })

  it('при «Без входа через Telegram» карточка бота завершена и объясняет режим', () => {
    renderCards(
      cardsStub({
        settings: {
          auth_method: 'none',
          bot_token_set: true,
          bot_username: 'testbot',
        },
        loginConfigured: false,
        legacyLoginReady: false,
        oidcLoginReady: false,
      }),
    )

    expect(screen.getByText('Готов')).toBeTruthy()
    expect(screen.queryByText('Почти готов')).toBeNull()
    expect(screen.getByText(/@testbot · Вход через Telegram выключен/)).toBeTruthy()
  })
})
