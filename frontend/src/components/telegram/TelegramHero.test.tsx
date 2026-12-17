// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramHero from './TelegramHero'
import type { TelegramSettingsHook } from './useTelegramSettings'

type TelegramHeroSettings = NonNullable<TelegramSettingsHook['settings']>

function heroStub(overrides: Partial<TelegramSettingsHook> = {}): TelegramSettingsHook {
  return {
    loading: false,
    loadError: null,
    settings: null,
    botUsername: '',
    relayEnabled: false,
    interactiveEnabled: false,
    commandsConnected: false,
    relayError: '',
    loginConfigured: false,
    load: vi.fn(),
    ...overrides,
  } as unknown as TelegramSettingsHook
}

afterEach(cleanup)

describe('TelegramHero: статус при ошибке загрузки', () => {
  it('показывает ошибку, а не «Не настроен»', () => {
    render(<TelegramHero tg={heroStub({ loadError: 'Нет связи с панелью' })} />)
    expect(screen.getByText('Не удалось загрузить')).toBeTruthy()
    expect(screen.queryByText('Не настроен')).toBeNull()
  })

  it('при успешной загрузке без токена показывает «Не настроен»', () => {
    render(<TelegramHero tg={heroStub()} />)
    expect(screen.getByText('Не настроен')).toBeTruthy()
  })

  it('режим «Без входа через Telegram» не считается незавершённой настройкой', () => {
    render(
      <TelegramHero
        tg={heroStub({
          settings: { bot_token_set: true, auth_method: 'none' } as unknown as TelegramHeroSettings,
          botUsername: 'bot',
          loginConfigured: false,
        })}
      />,
    )
    expect(screen.getByText('Вход через Telegram выключен')).toBeTruthy()
    expect(screen.queryByText('Настройка не завершена')).toBeNull()
  })
})
