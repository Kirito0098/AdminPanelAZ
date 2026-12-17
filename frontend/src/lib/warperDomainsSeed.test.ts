import { describe, expect, it } from 'vitest'
import {
  buildUserDomainsTextFromItems,
  resolveWarperDomainsSeedText,
  warperDomainsPayloadMatchesState,
  warperDomainsSeedKey,
  withSavedWarperDomainsText,
} from './warperDomainsSeed'

const payload = (userText: string, gemini = false, chatgpt = false) => ({
  domains: [{ domain: 'stale.example', type: 'user' }],
  user_text: userText,
  lists: { gemini, chatgpt },
})

describe('resolveWarperDomainsSeedText', () => {
  it('prefers explicit user_text over parsed items', () => {
    expect(resolveWarperDomainsSeedText(payload('a.com\n'))).toBe('a.com')
  })

  it('builds user text from user-type items when user_text is absent', () => {
    const text = resolveWarperDomainsSeedText({
      domains: [
        { domain: 'a.com', type: 'user' },
        { domain: 'gemini.com', type: 'gemini' },
      ],
    })
    expect(text).toBe(buildUserDomainsTextFromItems([{ domain: 'a.com', type: 'user' }]))
  })
})

describe('warperDomainsSeedKey', () => {
  it('changes when the seeded text, list flags or node changes', () => {
    const base = warperDomainsSeedKey(1, payload('a.com\n', true, false))
    expect(warperDomainsSeedKey(1, payload('a.com\n', true, false))).toBe(base)
    expect(warperDomainsSeedKey(2, payload('a.com\n', true, false))).not.toBe(base)
    expect(warperDomainsSeedKey(1, payload('b.com\n', true, false))).not.toBe(base)
    expect(warperDomainsSeedKey(1, payload('a.com\n', false, true))).not.toBe(base)
  })

  it('keeps fetch mode when the parent has no payload yet', () => {
    expect(warperDomainsSeedKey(1, null)).toBe('1:fetch')
    expect(warperDomainsSeedKey(null, null)).toBe('local:fetch')
  })
})

describe('withSavedWarperDomainsText', () => {
  it('stores the saved draft and current list flags', () => {
    const next = withSavedWarperDomainsText(payload('a.com\n', true, false), 'b.com\n', {
      gemini: true,
      chatgpt: true,
    })
    expect(next.user_text).toBe('b.com\n')
    expect(next.lists).toEqual({ gemini: true, chatgpt: true })
    expect(resolveWarperDomainsSeedText(next)).toBe('b.com')
  })

  it('does not resurrect old domains when the user saves an empty list', () => {
    const next = withSavedWarperDomainsText(payload('a.com\n'), '', { gemini: false, chatgpt: false })
    expect(next.user_text).toBe('')
    expect(next.domains).toEqual([])
    expect(resolveWarperDomainsSeedText(next)).toBe('# Пользовательские домены:\n')
  })
})

describe('warperDomainsPayloadMatchesState', () => {
  it('matches just-saved text with a trailing newline difference', () => {
    const next = withSavedWarperDomainsText(payload('a.com\n'), 'b.com\n', {
      gemini: true,
      chatgpt: false,
    })
    expect(
      warperDomainsPayloadMatchesState(next, {
        savedText: 'b.com\n',
        draftText: 'b.com\n',
        lists: { gemini: true, chatgpt: false },
      }),
    ).toBe(true)
  })

  it('does not match stale text or different list flags', () => {
    expect(
      warperDomainsPayloadMatchesState(payload('a.com\n', true, false), {
        savedText: 'b.com\n',
        draftText: 'b.com\n',
        lists: { gemini: true, chatgpt: false },
      }),
    ).toBe(false)
    expect(
      warperDomainsPayloadMatchesState(payload('b.com\n', true, true), {
        savedText: 'b.com\n',
        draftText: 'b.com\n',
        lists: { gemini: true, chatgpt: false },
      }),
    ).toBe(false)
  })

  it('matches an unchanged saved baseline while a dirty draft is edited', () => {
    expect(
      warperDomainsPayloadMatchesState(payload('b.com\n', true, false), {
        savedText: 'b.com\n',
        draftText: 'edited.com\n',
        lists: { gemini: true, chatgpt: false },
      }),
    ).toBe(true)
  })
})
