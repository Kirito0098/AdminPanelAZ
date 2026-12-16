import { describe, expect, it } from 'vitest'

import { pluralRu } from '@/lib/plural'
import {
  adminConfigsSubtitle,
  clientsSubtitle,
  configsSubtitle,
  requestsSubtitle,
  threadsSubtitle,
  unlockCodesSubtitle,
} from '@/tg-mini/lib/subtitles'

describe('pluralRu', () => {
  it.each([
    [1, 'конфиг'],
    [2, 'конфига'],
    [5, 'конфигов'],
    [11, 'конфигов'],
    [21, 'конфиг'],
    [22, 'конфига'],
  ])('%i -> %s', (n, word) => {
    expect(pluralRu(n, ['конфиг', 'конфига', 'конфигов'])).toBe(word)
  })
})

describe('Mini App subtitles', () => {
  it('declines config and name counts', () => {
    expect(configsSubtitle(5, 5)).toBe('5 конфигов на 5 именах')
    expect(configsSubtitle(21, 2)).toBe('21 конфиг на 2 именах')
    expect(configsSubtitle(1, 1)).toBe('1 конфиг на 1 имени')
  })

  it('declines the other page counters', () => {
    expect(adminConfigsSubtitle(21)).toBe('21 конфиг на активном сервере')
    expect(clientsSubtitle(21)).toBe('21 абонент')
    expect(threadsSubtitle(2)).toBe('2 диалога')
  })

  it('declines the unlock key counter', () => {
    expect(unlockCodesSubtitle(1)).toBe('1 unlock-ключ')
    expect(unlockCodesSubtitle(3)).toBe('3 unlock-ключа')
    expect(unlockCodesSubtitle(5)).toBe('5 unlock-ключей')
    expect(unlockCodesSubtitle(21)).toBe('21 unlock-ключ')
  })

  it('reports a truncated request queue instead of pretending it is complete', () => {
    expect(requestsSubtitle(123, 100)).toBe(
      '123 ожидают решения · показаны первые 100',
    )
    expect(requestsSubtitle(1, 1)).toBe('1 ожидает решения')
  })

  it('declines the shown count, including the singular form', () => {
    expect(requestsSubtitle(5, 1)).toBe('5 ожидают решения · показан 1')
    expect(requestsSubtitle(5, 2)).toBe('5 ожидают решения · показаны первые 2')
    expect(requestsSubtitle(5, 5)).toBe('5 ожидают решения')
  })
})
