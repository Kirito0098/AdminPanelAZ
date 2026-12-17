// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import NocDataFreshness from '@/components/noc/NocDataFreshness'

afterEach(cleanup)

describe('NocDataFreshness data source badge', () => {
  it.each([
    ['management_socket', 'сокет управления'],
    ['status_log', 'журнал статусов'],
    ['db_fallback', 'сессии из БД'],
    ['federated', 'все узлы'],
    ['management_socket+db_sessions', 'сокет управления + сессии из БД'],
    ['status_log+db_sessions', 'журнал статусов + сессии из БД'],
    ['none', 'нет данных'],
  ])('labels %s', (source, text) => {
    render(<NocDataFreshness dataSource={source} />)
    expect(screen.getByText(new RegExp(text.replace('+', '\\+')))).toBeTruthy()
    expect(screen.queryByText(/не определён/)).toBeNull()
  })

  it('keeps the fallback for an unknown source', () => {
    render(<NocDataFreshness dataSource="mystery" />)
    expect(screen.getByText(/не определён/)).toBeTruthy()
  })
})
