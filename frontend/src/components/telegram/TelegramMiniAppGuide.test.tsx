// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'
import TelegramMiniAppGuide from './TelegramMiniAppGuide'

afterEach(cleanup)

function renderGuide(botConfigured: boolean) {
  render(
    <MemoryRouter>
      <TelegramMiniAppGuide miniAppUrl="https://panel.example/api/tg-mini" botConfigured={botConfigured} />
    </MemoryRouter>,
  )
  fireEvent.click(screen.getByRole('button', { name: /Инструкция/ }))
}

describe('TelegramMiniAppGuide: готовность бота', () => {
  it('не требует настройки входа, если токен и username бота сохранены', () => {
    renderGuide(true)

    expect(screen.queryByText('Сначала настройте бота')).toBeNull()
  })

  it('предупреждает, если бот не настроен', () => {
    renderGuide(false)

    expect(screen.getByText('Сначала настройте бота')).toBeTruthy()
  })
})
