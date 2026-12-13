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

describe('passkeys: русские тексты ошибок', () => {
  it('отмена или таймаут системного окна не показывают английский текст', async () => {
    startAuth.mockRejectedValueOnce(
      new DOMException('The operation either timed out or was not allowed.', 'NotAllowedError'),
    )

    const error = await authenticatePasskey({ sessionKey: 'session', challenge: 'c' }).catch((err: Error) => err)

    expect(error instanceof Error ? error.message : '').toMatch(/окно закрыто или истекло время/)
    expect(error instanceof Error ? error.message : '').not.toMatch(/timed out|not allowed/)
  })

  it('прерванная операция WebAuthn переводится на русский', async () => {
    startReg.mockRejectedValueOnce(new DOMException('The user aborted a request.', 'AbortError'))

    await expect(registerPasskey({ sessionKey: 'session' })).rejects.toThrow(/окно закрыто или истекло время/)
  })

  it('отсутствующая сессия подтверждения не показывается как «Passkey session expired»', async () => {
    const error = await registerPasskey({}).catch((err: Error) => err)

    expect(error instanceof Error ? error.message : '').not.toMatch(/session expired/i)
    expect(error instanceof Error ? error.message : '').toMatch(/Сессия подтверждения/)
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
