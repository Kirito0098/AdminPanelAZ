import { ApiError } from '@/api/client'

export function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message
  if (err instanceof Error && err.message.trim() && /[А-Яа-яЁё]/.test(err.message)) {
    return err.message
  }
  return fallback
}
