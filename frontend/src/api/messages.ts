import { apiFetch, apiFetchResponse } from './http'
import type { MessageThread, SendMessageResult, UserMessageItem } from '../types'

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  const suffix = search.toString()
  return suffix ? `?${suffix}` : ''
}

export async function getMessageThreads(
  params: {
    q?: string
    unread?: boolean
    status?: number
    limit?: number
    offset?: number
    beforeLastMessageId?: number
  } = {},
) {
  return apiFetch<MessageThread[]>(
    `/messages/threads${query({
      q: params.q,
      status: params.status,
      unread: params.unread ? 1 : undefined,
      limit: params.limit,
      offset: params.offset,
      before_last_message_id: params.beforeLastMessageId,
    })}`,
  )
}

export async function getMessageUnreadCount() {
  return apiFetch<{ count: number }>('/messages/unread-count')
}

export async function getUserMessages(
  userId: number,
  params: { beforeId?: number; limit?: number } = {},
) {
  return apiFetch<UserMessageItem[]>(
    `/messages/${userId}${query({ before_id: params.beforeId, limit: params.limit })}`,
  )
}

export async function markMessagesRead(userId: number, ids?: number[]) {
  return apiFetch<{ marked: number }>(`/messages/${userId}/read`, {
    method: 'POST',
    ...(ids !== undefined ? { body: JSON.stringify({ ids }) } : {}),
  })
}

export async function getUserUnreadCount(userId: number) {
  return apiFetch<{ count: number }>(`/messages/${userId}/unread`)
}

export interface MessageNote {
  id: number
  text: string
  author: string
  created_at: string
}

export function listMessageNotes(userId: number) {
  return apiFetch<MessageNote[]>(`/messages/${userId}/notes`)
}

export function addMessageNote(userId: number, text: string) {
  return apiFetch<MessageNote>(`/messages/${userId}/notes`, { method: 'POST', body: JSON.stringify({ text }) })
}

export function setMessageStatus(userId: number, status: number) {
  return apiFetch<{ status: number }>(`/messages/${userId}/status`, { method: 'PATCH', body: JSON.stringify({ status }) })
}

export async function sendUserMessage(
  userId: number,
  text: string,
  extra: { reply_to_id?: number; file?: File; key?: string } = {},
) {
  const headers = extra.key ? { 'Idempotency-Key': extra.key } : undefined
  if (extra.file) {
    const body = new FormData()
    body.append('file', extra.file)
    body.append('text', text)
    if (extra.reply_to_id != null) body.append('reply_to_id', String(extra.reply_to_id))
    return apiFetch<SendMessageResult>(`/messages/${userId}/file`, { method: 'POST', headers, body })
  }
  return apiFetch<SendMessageResult>(`/messages/${userId}`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ text, reply_to_id: extra.reply_to_id }),
  })
}

/** GET /messages/{userId}/{messageId}/attachment — фото из переписки (JPEG). */
export async function getMessageAttachment(userId: number, messageId: number): Promise<Blob> {
  const response = await apiFetchResponse(`/messages/${userId}/${messageId}/attachment`)
  return response.blob()
}
