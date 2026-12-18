import type { WarperDomainsResponse } from '@/types'

export function buildUserDomainsTextFromItems(
  domains: Array<{ domain?: string | null; name?: string | null; type?: string | null } | string>,
): string {
  const lines = ['# Пользовательские домены:']
  for (const item of domains) {
    if (typeof item === 'string') {
      lines.push(item)
      continue
    }
    if (item.type && item.type !== 'user') continue
    const label = item.domain ?? item.name
    if (label) lines.push(label)
  }
  return `${lines.join('\n')}\n`
}

export function resolveWarperDomainsSeedText(
  payload: Pick<WarperDomainsResponse, 'user_text' | 'domains'> | null | undefined,
): string {
  const userText = payload?.user_text?.trim()
  if (userText) return userText
  return buildUserDomainsTextFromItems(payload?.domains ?? [])
}

export function warperDomainsSeedKey(
  nodeId: number | string | null | undefined,
  payload: WarperDomainsResponse | null | undefined,
): string {
  const node = nodeId ?? 'local'
  if (!payload) return `${node}:fetch`
  const flags = `${payload.lists?.gemini ? 1 : 0}${payload.lists?.chatgpt ? 1 : 0}`
  return `${node}:seeded:${flags}:${resolveWarperDomainsSeedText(payload)}`
}

export function withSavedWarperDomainsText(
  current: WarperDomainsResponse | null | undefined,
  savedText: string,
  lists?: WarperDomainsResponse['lists'],
): WarperDomainsResponse {
  const base: WarperDomainsResponse = current ?? { domains: [] }
  const next: WarperDomainsResponse = {
    ...base,
    user_text: savedText,
    lists: lists ?? base.lists,
  }
  if (!savedText.trim()) next.domains = []
  return next
}

export function warperDomainsPayloadMatchesState(
  payload: WarperDomainsResponse,
  state: {
    savedText: string
    draftText: string
    lists: { gemini: boolean; chatgpt: boolean }
  },
): boolean {
  if (resolveWarperDomainsSeedText(payload).trim() !== state.savedText.trim()) return false
  return (
    Boolean(payload.lists?.gemini) === state.lists.gemini &&
    Boolean(payload.lists?.chatgpt) === state.lists.chatgpt
  )
}
