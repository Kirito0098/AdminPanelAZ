import { describe, expect, it } from 'vitest'

import { formatBytes } from '@/lib/trafficFormat'

const NBSP = '\u00A0'

describe('formatBytes', () => {
  it('prints Russian unit names', () => {
    expect(formatBytes(0)).toBe(`0${NBSP}Б`)
    expect(formatBytes(512)).toBe(`512${NBSP}Б`)
    expect(formatBytes(1024)).toBe(`1,0${NBSP}КБ`)
    expect(formatBytes(1024 ** 2)).toBe(`1,0${NBSP}МБ`)
    expect(formatBytes(1024 ** 3)).toBe(`1,00${NBSP}ГБ`)
    expect(formatBytes(1024 ** 4)).toBe(`1,00${NBSP}ТБ`)
  })

  it('separates decimals with a comma', () => {
    expect(formatBytes(1536)).toBe(`1,5${NBSP}КБ`)
    expect(formatBytes(1.17 * 1024 ** 3)).toBe(`1,17${NBSP}ГБ`)
    expect(formatBytes(798.48 * 1024 ** 3)).toBe(`798,48${NBSP}ГБ`)
  })

  it('returns a dash for invalid values', () => {
    expect(formatBytes(-1)).toBe('—')
    expect(formatBytes(Number.NaN)).toBe('—')
    expect(formatBytes(Number.POSITIVE_INFINITY)).toBe('—')
  })
})
