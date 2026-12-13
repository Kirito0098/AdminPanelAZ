// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { copyText } from './clipboard'

function stubClipboard(writeText: (value: string) => Promise<void>) {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
}

function stubExecCommand(impl: () => boolean) {
  Object.defineProperty(document, 'execCommand', { configurable: true, value: impl })
}

function stubSecureContext(value: boolean) {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value })
}

afterEach(() => {
  Reflect.deleteProperty(navigator, 'clipboard')
  Reflect.deleteProperty(document, 'execCommand')
  Reflect.deleteProperty(window, 'isSecureContext')
  vi.restoreAllMocks()
})

describe('copyText', () => {
  it('uses Clipboard API exactly once in a secure context', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    stubSecureContext(true)
    stubExecCommand(() => {
      throw new Error('fallback must not be used')
    })

    await expect(copyText('hello')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledTimes(1)
    expect(writeText).toHaveBeenCalledWith('hello')
  })

  it('falls back to execCommand outside a secure context', async () => {
    stubSecureContext(false)
    stubExecCommand(() => true)
    const execSpy = vi.spyOn(document, 'execCommand')
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)

    await expect(copyText('http-install')).resolves.toBe(true)
    expect(writeText).not.toHaveBeenCalled()
    expect(execSpy).toHaveBeenCalledWith('copy')
  })

  it('falls back when clipboard is missing entirely', async () => {
    stubSecureContext(true)
    stubExecCommand(() => true)

    await expect(copyText('no-api')).resolves.toBe(true)
  })

  it('falls back when the clipboard promise rejects', async () => {
    stubSecureContext(true)
    stubClipboard(() => Promise.reject(new Error('NotAllowedError')))
    stubExecCommand(() => true)

    await expect(copyText('denied')).resolves.toBe(true)
  })

  it('returns false when both paths fail', async () => {
    stubSecureContext(false)
    stubExecCommand(() => false)

    await expect(copyText('nope')).resolves.toBe(false)
  })

  it('removes the temporary textarea from the DOM', async () => {
    stubSecureContext(false)
    stubExecCommand(() => true)
    const before = document.body.childElementCount

    await copyText('x')

    expect(document.body.childElementCount).toBe(before)
  })
})
