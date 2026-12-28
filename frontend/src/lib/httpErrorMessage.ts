const HTML_TITLE_RE = /<title>\s*([^<]+?)\s*<\/title>/i
const HTML_H1_RE = /<h1>\s*([^<]+?)\s*<\/h1>/i

const STATUS_MESSAGES: Record<number, string> = {
  400: 'Некорректный запрос (400).',
  401: 'Требуется авторизация (401).',
  403: 'Доступ запрещён (403).',
  404: 'Запрос не найден (404). Проверьте адрес панели или путь доступа.',
  408: 'Превышено время ожидания запроса (408).',
  429: 'Слишком много запросов (429). Подождите несколько секунд.',
  500: 'Внутренняя ошибка сервера (500).',
  502: 'Сервер временно недоступен (502). Возможен перезапуск панели — подождите и обновите страницу.',
  503: 'Сервис временно недоступен (503). Подождите и обновите страницу.',
  504: 'Превышено время ожидания ответа сервера (504).',
}

function looksLikeHtmlBody(body: string): boolean {
  const text = body.trim().toLowerCase()
  return (
    text.startsWith('<!doctype') ||
    text.startsWith('<html') ||
    (text.includes('<html') && text.includes('</html>')) ||
    (text.includes('<head>') && text.includes('<body>'))
  )
}

function extractHtmlTitle(body: string): string | null {
  const match = HTML_TITLE_RE.exec(body) || HTML_H1_RE.exec(body)
  return match?.[1]?.trim() || null
}

function defaultStatusMessage(status: number, fallback: string): string {
  return STATUS_MESSAGES[status] || `${fallback} (код ${status})`
}

function normalizeHttpErrorDetail(
  detail: string,
  status: number,
  fallback = 'Ошибка запроса',
): string {
  const trimmed = detail.trim()
  if (!trimmed) return defaultStatusMessage(status, fallback)

  if (looksLikeHtmlBody(trimmed)) {
    const title = extractHtmlTitle(trimmed)
    if (title && STATUS_MESSAGES[status]) return STATUS_MESSAGES[status]
    if (title) return `Ошибка сервера: ${title}`
    return defaultStatusMessage(status, fallback)
  }

  if (trimmed.length > 400) {
    return `${trimmed.slice(0, 397)}…`
  }

  return trimmed
}

function formatErrorList(items: unknown): string | null {
  if (!Array.isArray(items)) return null
  const messages = items
    .map((item) => {
      if (typeof item === 'string') return item.trim()
      if (item && typeof item === 'object' && 'message' in item) {
        const message = (item as { message?: unknown }).message
        return typeof message === 'string' ? message.trim() : ''
      }
      return ''
    })
    .filter(Boolean)
  return messages.length ? messages.join('; ') : null
}

function formatValidationIssues(items: unknown[]): string {
  // Свои проверки сервер объясняет по-русски; английские тексты Pydantic человеку не помогут.
  const explained = items
    .map((item) => (item as { msg?: unknown })?.msg)
    .filter((msg): msg is string => typeof msg === 'string' && /[а-яё]/i.test(msg))
    .map((msg) => msg.replace(/^Value error, /, ''))
  if (explained.length) return [...new Set(explained)].join('; ')

  const fields = items
    .map((item) => {
      const loc = (item as { loc?: unknown })?.loc
      if (!Array.isArray(loc)) return ''
      return loc
        .slice(1)
        .filter((part) => typeof part === 'string' || typeof part === 'number')
        .join('.')
    })
    .filter(Boolean)
  const unique = [...new Set(fields)]
  return unique.length
    ? `Проверьте введённые данные: ${unique.join(', ')}`
    : 'Проверьте введённые данные.'
}

export function parseHttpErrorBody(
  body: string | null | undefined,
  status: number,
  fallback = 'Ошибка запроса',
): string {
  if (!body?.trim()) return defaultStatusMessage(status, fallback)

  try {
    const data = JSON.parse(body) as { detail?: unknown; message?: unknown }
    if (Array.isArray(data.detail)) {
      return formatValidationIssues(data.detail)
    }
    if (data.detail != null) {
      let detailText: string
      if (typeof data.detail === 'string') {
        detailText = data.detail
      } else if (typeof data.detail === 'object' && data.detail) {
        const detail = data.detail as { message?: unknown; errors?: unknown }
        if (typeof detail.message === 'string') {
          detailText = detail.message
        } else {
          const errorsText = formatErrorList(detail.errors)
          if (errorsText) return normalizeHttpErrorDetail(errorsText, status, fallback)
          return defaultStatusMessage(status, fallback)
        }
      } else {
        return defaultStatusMessage(status, fallback)
      }
      return normalizeHttpErrorDetail(detailText, status, fallback)
    }
    if (typeof data.message === 'string') {
      return normalizeHttpErrorDetail(data.message, status, fallback)
    }
  } catch {
    // not JSON — treat as plain text or HTML
  }

  return normalizeHttpErrorDetail(body, status, fallback)
}
