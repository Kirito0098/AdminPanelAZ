export type LimitsFeedback = { tone: 'success' | 'error' | 'info'; text: string }

export interface LimitsSaveOutcome {
  limitsError?: string
  telegramError?: string
}

export function limitsSaveFeedback(outcome: LimitsSaveOutcome): LimitsFeedback {
  const { limitsError, telegramError } = outcome
  if (!limitsError && !telegramError) {
    return { tone: 'success', text: 'Лимиты сохранены' }
  }
  if (!limitsError && telegramError) {
    return { tone: 'error', text: `Лимиты сохранены, лимит команд бота — нет: ${telegramError}` }
  }
  if (limitsError && !telegramError) {
    return { tone: 'error', text: `Лимит команд бота сохранён, лимиты — нет: ${limitsError}` }
  }
  return {
    tone: 'error',
    text: `Не удалось сохранить лимиты — ${limitsError}; лимит команд бота — ${telegramError}`,
  }
}
