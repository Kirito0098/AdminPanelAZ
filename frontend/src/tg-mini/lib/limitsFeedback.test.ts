import { describe, expect, it } from 'vitest'

import { limitsSaveFeedback, type LimitsSaveOutcome } from '@/tg-mini/lib/limitsFeedback'

describe('limitsSaveFeedback', () => {
  it('reports a full save as success', () => {
    expect(limitsSaveFeedback({}).tone).toBe('success')
  })

  it('reports a partial failure as an error and includes each failed reason', () => {
    const cases: Array<{ outcome: LimitsSaveOutcome; reasons: string[] }> = [
      { outcome: { telegramError: '422: bad value' }, reasons: ['422: bad value'] },
      { outcome: { limitsError: '500: server error' }, reasons: ['500: server error'] },
      { outcome: { limitsError: 'a', telegramError: 'b' }, reasons: ['a', 'b'] },
    ]
    for (const { outcome, reasons } of cases) {
      const feedback = limitsSaveFeedback(outcome)
      expect(feedback.tone).toBe('error')
      for (const reason of reasons) {
        expect(feedback.text).toContain(reason)
      }
    }
  })
})
