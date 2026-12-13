import { describe, expect, it } from 'vitest'

import { pluralRu } from '@/lib/plural'

const FORMS = ['файл', 'файла', 'файлов'] as const

describe('pluralRu', () => {
  it.each([
    [0, 'файлов'],
    [1, 'файл'],
    [2, 'файла'],
    [4, 'файла'],
    [5, 'файлов'],
    [11, 'файлов'],
    [14, 'файлов'],
    [21, 'файл'],
    [22, 'файла'],
    [25, 'файлов'],
    [101, 'файл'],
    [111, 'файлов'],
    [183, 'файла'],
  ])('declines %i as %s', (n, word) => {
    expect(pluralRu(n, FORMS)).toBe(word)
  })

  it('declines fractional counts in the genitive singular', () => {
    expect(pluralRu(0.5, FORMS)).toBe('файла')
    expect(pluralRu(1.5, FORMS)).toBe('файла')
    expect(pluralRu(5.5, FORMS)).toBe('файла')
  })

  it('falls back to the third form for negative and non-finite counts', () => {
    expect(pluralRu(-1, FORMS)).toBe('файлов')
    expect(pluralRu(Number.NaN, FORMS)).toBe('файлов')
    expect(pluralRu(Number.POSITIVE_INFINITY, FORMS)).toBe('файлов')
  })
})
