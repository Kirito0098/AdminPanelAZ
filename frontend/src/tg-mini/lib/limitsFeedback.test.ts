import { describe, expect, it } from 'vitest'

import { limitsSaveFeedback } from '@/tg-mini/lib/limitsFeedback'

describe('limitsSaveFeedback', () => {
  it('reports a full save', () => {
    expect(limitsSaveFeedback({})).toEqual({ tone: 'success', text: 'Лимиты сохранены' })
  })

  it('names the bot limit when only it failed', () => {
    const feedback = limitsSaveFeedback({ telegramError: '422: недопустимое значение' })
    expect(feedback.tone).toBe('error')
    expect(feedback.text).toMatch(/Лимиты сохранены/)
    expect(feedback.text).toMatch(/лимит команд бота — нет: 422/)
  })

  it('shows a partial save (limits failed) as an error, not neutral info', () => {
    const feedback = limitsSaveFeedback({ limitsError: '500: ошибка сервера' })
    expect(feedback.tone).toBe('error')
    expect(feedback.text).toMatch(/Лимит команд бота сохранён/)
    expect(feedback.text).toMatch(/лимиты — нет: 500/)
  })

  it('reports both failures without hiding either reason', () => {
    const feedback = limitsSaveFeedback({ limitsError: 'a', telegramError: 'b' })
    expect(feedback.tone).toBe('error')
    expect(feedback.text).toContain('a')
    expect(feedback.text).toContain('b')
  })
})
