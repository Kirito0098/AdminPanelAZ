import { createContext, useContext, type Dispatch, type SetStateAction } from 'react'
import { randomId } from '@/lib/randomId'

// The subscriber has one conversation. Admin drafts are keyed by the recipient.
export type Quote = { id: number; text: string }
type Draft = { text: string; quote?: Quote; key: string }
export type Drafts = Partial<Record<number | 'support', Draft>>
export const DraftContext = createContext<[Drafts, Dispatch<SetStateAction<Drafts>>] | null>(null)

export function useChatDrafts() {
  const state = useContext(DraftContext)
  if (!state) throw new Error('Missing ChatDrafts')
  const [drafts, setDrafts] = state
  function update(key: keyof Drafts, text: string, quote?: Quote) {
    const current = drafts[key]
    // Keep the key for the same wire payload, including after a lost response.
    const same = current && current.text.trim() === text.trim() && current.quote?.id === quote?.id
    const value = text || quote ? { text, quote, key: same ? current.key : randomId() } : undefined
    setDrafts((prev) => {
      // The reply may finish after the author returned and started another draft.
      if (!value && prev[key]?.key !== current?.key) return prev
      const next = { ...prev }
      if (value) next[key] = value
      else delete next[key]
      return next
    })
  }
  return { drafts, update }
}
