// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import Awg2HelpStub from './Awg2HelpStub'

afterEach(cleanup)

describe('Awg2HelpStub: справка соответствует вкладкам', () => {
  it('описывает только экспорт в «Бэкап» и перечисляет все вкладки', () => {
    render(<Awg2HelpStub health={null} />)

    expect(screen.getByText(/вкладка «Бэкап» скачивает узкий экспорт/)).toBeTruthy()
    expect(screen.getByText(/Настройки → Бэкапы/)).toBeTruthy()
    expect(screen.getByText(/Вкладки: обфускация, бэкап, маршруты, справка\./)).toBeTruthy()
  })
})
