import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, getBackgroundTask } from '@/api/client'
import type { BackgroundTask } from '@/types'

const DEFAULT_INTERVAL_MS = 1500
const DEFAULT_TIMEOUT_MS = 900_000
const MAX_CONSECUTIVE_ERRORS = 3
const RATE_LIMIT_BACKOFF_MS = 5000
const TRANSIENT_BACKOFF_MS = 4000
const MAX_BACKOFF_MS = 30_000

/** Связи не было дольше срока: чем кончилась задача, панель не знает. */
export const TASK_OUTCOME_UNKNOWN =
  'Не удалось узнать итог: нет связи с панелью. Задача могла завершиться — проверьте результат, прежде чем повторять.'

/** Обрыв связи, перезапуск панели, занятый сервер: о самой задаче это ничего не говорит. */
function isConnectionFailure(err: unknown): boolean {
  return !(err instanceof ApiError) || err.status === 0 || err.status === 408 || err.status >= 500
}

type BackgroundTaskFetcher = (taskId: string) => Promise<BackgroundTask>

export interface BackgroundTaskPollOptions {
  intervalMs?: number
  /** Сколько ждать ответа панели; пока она отвечает, что задача идёт, опрос продолжается. */
  timeoutMs?: number
  fetchTask?: BackgroundTaskFetcher
  formatPollError?: (message: string) => string
  /** Не показывать нижнюю полосу прогресса (тихий опрос). */
  showProgress?: boolean
  /** Временные сбои опроса (502 при перезапуске) — не считать ошибкой. */
  isTransientPollError?: (err: unknown, message: string) => boolean
  transientProgressStage?: string
  initialTask?: BackgroundTask
  /** Прежняя задача доводится до конца незаметно: её onComplete/onError сработают. */
  keepPrevious?: boolean
  onProgress?: (task: BackgroundTask) => void
  onComplete?: (task: BackgroundTask) => void
  onError?: (task: BackgroundTask | null, message: string) => void
}

/** Один запуск опроса: ответ старой задачи не должен задевать новую. */
interface PollRun {
  taskId: string
  options: BackgroundTaskPollOptions
  task: BackgroundTask
  lastAnswerAt: number
  errorCount: number
  nextDelay: number | null
  timer: ReturnType<typeof setTimeout> | null
  active: boolean
}

export function useBackgroundTaskPoll() {
  const [task, setTask] = useState<BackgroundTask | null>(null)
  const [polling, setPolling] = useState(false)
  const runsRef = useRef(new Set<PollRun>())
  const currentRef = useRef<PollRun | null>(null)

  const finishRun = useCallback((run: PollRun) => {
    run.active = false
    if (run.timer) clearTimeout(run.timer)
    run.timer = null
    runsRef.current.delete(run)
    if (currentRef.current === run) setPolling(false)
  }, [])

  const stopPoll = useCallback(() => {
    for (const run of [...runsRef.current]) finishRun(run)
  }, [finishRun])

  const pollOnce = useCallback(
    async (run: PollRun): Promise<void> => {
      const opts = run.options
      const show = (next: (prev: BackgroundTask | null) => BackgroundTask | null) => {
        if (opts.showProgress !== false && currentRef.current === run) setTask(next)
      }
      try {
        const current = await (opts.fetchTask ?? getBackgroundTask)(run.taskId)
        if (!run.active) return
        if (!current?.task_id) {
          throw new ApiError('Некорректный ответ сервера о статусе задачи', 500)
        }
        run.errorCount = 0
        run.lastAnswerAt = Date.now()
        run.task = current
        show(() => current)
        opts.onProgress?.(current)
        if (current.status === 'completed') {
          finishRun(run)
          opts.onComplete?.(current)
        } else if (current.status === 'failed') {
          finishRun(run)
          opts.onError?.(current, current.error || current.message || 'Задача завершилась с ошибкой')
        }
      } catch (err) {
        if (!run.active) return
        const isRateLimit = err instanceof ApiError && err.status === 429
        const rawMessage = err instanceof ApiError ? err.message : 'Ошибка отслеживания задачи'
        const message = opts.formatPollError?.(rawMessage) ?? rawMessage

        const custom = opts.isTransientPollError?.(err, message) ?? false
        if (custom || isConnectionFailure(err)) {
          if (Date.now() - run.lastAnswerAt > (opts.timeoutMs ?? DEFAULT_TIMEOUT_MS)) {
            finishRun(run)
            opts.onError?.(run.task, TASK_OUTCOME_UNKNOWN)
            return
          }
          const stage = custom
            ? (opts.transientProgressStage ?? 'Сервис перезапускается. Подождите и откройте новый адрес панели…')
            : 'Нет связи с панелью, повторяем…'
          show((prev) =>
            prev
              ? {
                  ...prev,
                  progress_stage: stage,
                  message: stage,
                }
              : prev,
          )
          run.nextDelay = Math.min(TRANSIENT_BACKOFF_MS * 2 ** run.errorCount, MAX_BACKOFF_MS)
          run.errorCount += 1
          return
        }

        show((prev) =>
          prev
            ? {
                ...prev,
                progress_stage: isRateLimit
                  ? 'Слишком много запросов, повтор через несколько секунд…'
                  : `Ошибка опроса: ${message}`,
                message: isRateLimit ? 'Слишком много запросов' : message,
              }
            : prev,
        )
        if (isRateLimit) {
          run.nextDelay = RATE_LIMIT_BACKOFF_MS
          return
        }
        run.errorCount += 1
        if (run.errorCount >= MAX_CONSECUTIVE_ERRORS) {
          finishRun(run)
          opts.onError?.(run.task, message)
        }
      }
    },
    [finishRun],
  )

  const runLoop = useCallback(
    async (run: PollRun) => {
      await pollOnce(run)
      if (!run.active) return
      const delay = run.nextDelay ?? run.options.intervalMs ?? DEFAULT_INTERVAL_MS
      run.nextDelay = null
      run.timer = setTimeout(() => void runLoop(run), delay)
    },
    [pollOnce],
  )

  const startPoll = useCallback(
    (taskId: string, options: BackgroundTaskPollOptions = {}) => {
      for (const run of [...runsRef.current]) {
        if (!options.keepPrevious || run.taskId === taskId) finishRun(run)
      }
      const run: PollRun = {
        taskId,
        options,
        task: options.initialTask ?? {
          task_id: taskId,
          task_type: '',
          status: 'queued',
          message: 'Запрос статуса задачи…',
          progress_percent: 0,
          progress_stage: 'Подключение к серверу…',
        },
        lastAnswerAt: Date.now(),
        errorCount: 0,
        nextDelay: null,
        timer: null,
        active: true,
      }
      runsRef.current.add(run)
      currentRef.current = run
      setPolling(true)
      setTask(options.showProgress !== false ? run.task : null)
      void runLoop(run)
    },
    [finishRun, runLoop],
  )

  useEffect(() => () => stopPoll(), [stopPoll])

  const syncTask = useCallback((next: BackgroundTask) => {
    if (!next?.task_id) return
    if (currentRef.current) currentRef.current.task = next
    setTask(next)
  }, [])

  return { task, polling, startPoll, stopPoll, syncTask }
}
