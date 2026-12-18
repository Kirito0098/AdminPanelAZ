// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TelegramPage from '@/pages/TelegramPage'

const auth = vi.hoisted(() => ({ role: 'user' }))

vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/components/telegram/useTelegramSettings', () => ({
  useTelegramSettings: () => ({ loading: false }),
}))
vi.mock('@/components/telegram/TelegramHero', () => ({ default: () => <div>telegram-hero</div> }))
vi.mock('@/components/telegram/TelegramDisableSection', () => ({ default: () => null }))
vi.mock('@/components/telegram/TelegramOverviewCards', () => ({ default: () => null }))
vi.mock('@/components/telegram/TelegramAlerts', () => ({ default: () => null }))
vi.mock('@/components/telegram/TelegramSettingsPanel', () => ({
  default: () => <div>telegram-settings</div>,
}))
vi.mock('@/components/telegram/telegramLabels', () => ({
  TELEGRAM_TAB_META: {
    bot: { label: 'Бот', shortLabel: 'Бот', description: '' },
    miniapp: { label: 'Mini App', shortLabel: 'Mini', description: '' },
    interactive: { label: 'Интерактив', shortLabel: 'И', description: '' },
    relay: { label: 'Ретранслятор', shortLabel: 'Р', description: '' },
    notify: { label: 'Уведомления', shortLabel: 'У', description: '' },
  },
}))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

afterEach(() => {
  cleanup()
  auth.role = 'user'
})

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/telegram']}>
      <Routes>
        <Route path="/telegram" element={<TelegramPage />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('TelegramPage: роль', () => {
  it('не-администратор не видит раздел Telegram', async () => {
    renderPage()

    expect(await screen.findByText('home')).toBeTruthy()
    expect(screen.queryByText('telegram-hero')).toBeNull()
  })

  it('администратор видит раздел', async () => {
    auth.role = 'admin'

    renderPage()

    expect(await screen.findByText('telegram-hero')).toBeTruthy()
  })
})
