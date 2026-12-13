// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramHero from './TelegramHero'
import type { TelegramSettingsHook } from './useTelegramSettings'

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
})
