import { useState, type ReactNode } from 'react'
import { DraftContext, type Drafts } from './useChatDrafts'

export function ChatDrafts({ children }: { children: ReactNode }) {
  const state = useState<Drafts>({})
  return <DraftContext.Provider value={state}>{children}</DraftContext.Provider>
}
