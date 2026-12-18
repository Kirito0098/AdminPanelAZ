import { API_BASE, apiFetch } from './http'

type StreamName =
  | 'monitoring'
  | 'warper_update'
  | 'awg2_install'
  | 'server_monitor'
  | 'notifications'

export interface StreamHandle {
  close: () => void
  reconnect: () => void
}

const MAX_RECONNECT_DELAY_MS = 60_000

export function computeReconnectDelayMs(baseDelayMs: number, failures: number): number {
  if (failures <= 0) return baseDelayMs
  // Задержка растёт экспоненциально и упирается в потолок: реконнект не прекращается
  // навсегда, поток восстанавливается сам после сна ноутбука или перезапуска панели.
  const exponential = Math.min(baseDelayMs * 2 ** Math.min(failures - 1, 30), MAX_RECONNECT_DELAY_MS)
  return Math.round(exponential * (0.5 + Math.random()))
}

export async function getStreamTicket(stream: StreamName): Promise<string> {
  const { ticket } = await apiFetch<{ ticket: string; expires_in_seconds: number }>('/stream-ticket', {
    method: 'POST',
    body: JSON.stringify({ stream }),
  })
  return ticket
}

export function openTicketEventSource(options: {
  stream: StreamName
  path: string
  params?: Record<string, string>
  attach: (source: EventSource) => void
  onError?: (message: string) => void
  onOpen?: () => void
  connectionLostMessage?: string
  reconnectDelayMs?: number
}): StreamHandle {
  let source: EventSource | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  let closed = false
  let connecting = false
  let failures = 0
  let errorReported = false

  const reportError = (message: string) => {
    if (errorReported) return
    errorReported = true
    options.onError?.(message)
  }

  const scheduleReconnect = () => {
    if (closed || options.reconnectDelayMs == null) return
    const delay = computeReconnectDelayMs(options.reconnectDelayMs, failures)
    failures += 1
    timer = setTimeout(() => {
      timer = undefined
      void connect()
    }, delay)
  }

  const connect = async () => {
    if (closed || connecting) return
    connecting = true
    let ticket: string
    try {
      ticket = await getStreamTicket(options.stream)
    } catch (err) {
      connecting = false
      if (closed) return
      const message = err instanceof Error ? err.message : 'Не удалось открыть поток'
      if (options.reconnectDelayMs != null) {
        reportError(message)
        scheduleReconnect()
      } else {
        options.onError?.(message)
      }
      return
    }
    connecting = false
    if (closed) return
    const query = new URLSearchParams({ ...options.params, ticket })
    const current = new EventSource(`${API_BASE}${options.path}?${query.toString()}`)
    source = current
    options.attach(current)
    current.addEventListener('open', () => {
      failures = 0
      errorReported = false
      options.onOpen?.()
    })
    current.addEventListener('error', (event) => {
      if (event instanceof MessageEvent) return
      current.close()
      if (source === current) source = null
      if (closed) return
      const message = options.connectionLostMessage ?? 'Соединение с потоком прервано'
      if (options.reconnectDelayMs != null) {
        reportError(message)
        scheduleReconnect()
      } else {
        options.onError?.(message)
      }
    })
  }

  const retryNow = () => {
    if (closed || options.reconnectDelayMs == null) return
    if (timer !== undefined) {
      clearTimeout(timer)
      timer = undefined
    }
    if (!source) void connect()
  }

  const onOnline = () => {
    failures = 0
    errorReported = false
    retryNow()
  }

  const onFocus = () => {
    if (source || timer === undefined) return
    failures = 0
    retryNow()
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('online', onOnline)
    window.addEventListener('focus', onFocus)
  }

  void connect()

  return {
    close: () => {
      closed = true
      if (timer !== undefined) clearTimeout(timer)
      if (typeof window !== 'undefined') {
        window.removeEventListener('online', onOnline)
        window.removeEventListener('focus', onFocus)
      }
      source?.close()
      source = null
    },
    reconnect: () => {
      if (closed) return
      if (timer !== undefined) {
        clearTimeout(timer)
        timer = undefined
      }
      source?.close()
      source = null
      failures = 0
      errorReported = false
      void connect()
    },
  }
}
