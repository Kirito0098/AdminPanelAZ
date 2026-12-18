import { describe, expect, it } from 'vitest'

import { requestsSubtitle } from '@/tg-mini/lib/subtitles'

describe('Mini App subtitles', () => {
  it('reports the shown count only when the request queue is truncated', () => {
    const numbers = (text: string): string[] => text.match(/\d+/g) ?? []
    expect(numbers(requestsSubtitle(123, 100))).toEqual(['123', '100'])
    expect(numbers(requestsSubtitle(1, 1))).toEqual(['1'])
    expect(numbers(requestsSubtitle(5, 1))).toEqual(['5', '1'])
    expect(numbers(requestsSubtitle(5, 2))).toEqual(['5', '2'])
    expect(numbers(requestsSubtitle(5, 5))).toEqual(['5'])
  })
})
