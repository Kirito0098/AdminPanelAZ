import { afterEach, describe, expect, it, vi } from 'vitest'
import { startAuthentication, startRegistration } from '@simplewebauthn/browser'
import { authenticatePasskey, registerPasskey } from './passkeys'

vi.mock('@simplewebauthn/browser', () => ({
  startAuthentication: vi.fn(),
  startRegistration: vi.fn(),
}))

const startAuth = vi.mocked(startAuthentication)
const startReg = vi.mocked(startRegistration)

afterEach(() => {
  vi.clearAllMocks()
})

describe('passkeys: ошибки WebAuthn не показываются сырым английским текстом', () => {
  it('отмена или таймаут системного окна превращаются в понятную ошибку', async () => {
    startAuth.mockRejectedValueOnce(
      new DOMException('The operation either timed out or was not allowed.', 'NotAllowedError'),
    )

    const error = await authenticatePasskey({ sessionKey: 'session', challenge: 'c' }).catch((err: Error) => err)

    const message = error instanceof Error ? error.message : ''
    expect(message.length).toBeGreaterThan(0)
    expect(message).not.toMatch(/timed out|not allowed/i)
  })

  it('прерванная операция WebAuthn не пробрасывает английский текст', async () => {
    startReg.mockRejectedValueOnce(new DOMException('The user aborted a request.', 'AbortError'))

    const error = await registerPasskey({ sessionKey: 'session' }).catch((err: Error) => err)

    const message = error instanceof Error ? error.message : ''
    expect(message.length).toBeGreaterThan(0)
    expect(message).not.toMatch(/aborted/i)
  })

  it('отсутствующая сессия подтверждения отклоняется до вызова WebAuthn', async () => {
    await expect(registerPasskey({})).rejects.toBeInstanceOf(Error)
    expect(startReg).not.toHaveBeenCalled()
  })

  it('успешный путь возвращает сессию и удостоверение', async () => {
    startReg.mockResolvedValueOnce({ id: 'credential-1' } as never)

    await expect(registerPasskey({ sessionKey: 'session' })).resolves.toEqual({
      sessionKey: 'session',
      credential: { id: 'credential-1' },
    })
  })
})
