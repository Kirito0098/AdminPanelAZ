// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'
import TelegramBotAuthGuide from './TelegramBotAuthGuide'

afterEach(cleanup)

describe('TelegramBotAuthGuide: ссылка на настройки уведомлений', () => {
  it('ведёт на вкладку уведомлений Telegram, а не в матрицу колокольчика', () => {
    render(
      <MemoryRouter>
        <TelegramBotAuthGuide panelDomain="panel.example" authMethod="legacy" />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: /Инструкция/ }))
    const link = screen.getByRole('link', { name: /Telegram → Уведомления/ })
    expect(link.getAttribute('href')).toBe('/telegram?tab=notify')
  })
})
