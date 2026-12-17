import { describe, expect, it } from 'vitest'

import { eventLineCountLabel } from '@/lib/eventLineCount'

describe('eventLineCountLabel', () => {
  it('shows the plain total when every line is available', () => {
    expect(eventLineCountLabel(12, 12)).toBe('12 строк')
  })

  it('states how many of the total lines the viewer holds when the tail is truncated', () => {
    expect(eventLineCountLabel(500, 50)).toBe('последние 50 из 500 строк')
  })

  it('reports an empty source', () => {
    expect(eventLineCountLabel(0, 0)).toBe('Нет событий')
  })
})
