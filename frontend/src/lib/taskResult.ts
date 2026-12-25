import type { BackgroundTask } from '@/types'

/** Итог фоновой задачи: готовый `result` либо JSON из `output`; null — там обычный текст или пусто. */
export function taskResult<T extends object>(task: BackgroundTask | null | undefined): Partial<T> | null {
  if (task?.result && typeof task.result === 'object') return task.result as Partial<T>
  if (!task?.output) return null
  try {
    const parsed: unknown = JSON.parse(task.output)
    return parsed && typeof parsed === 'object' ? (parsed as Partial<T>) : null
  } catch {
    return null
  }
}
