import {
  startAuthentication,
  startRegistration,
  type PublicKeyCredentialCreationOptionsJSON,
  type PublicKeyCredentialRequestOptionsJSON,
} from '@simplewebauthn/browser'

const SESSION_EXPIRED_MESSAGE = 'Сессия подтверждения устарела — запросите вход заново.'
const CANCELLED_MESSAGE =
  'Не удалось подтвердить passkey: окно закрыто или истекло время. Попробуйте снова.'

function isWebAuthnCancellation(err: unknown): boolean {
  if (!(err instanceof Error)) return false
  return err.name === 'NotAllowedError' || err.name === 'AbortError' || err.name === 'TimeoutError'
}

async function withRussianWebAuthnError<T>(action: () => Promise<T>): Promise<T> {
  try {
    return await action()
  } catch (err) {
    if (isWebAuthnCancellation(err)) throw new Error(CANCELLED_MESSAGE)
    throw err
  }
}

export async function registerPasskey(optionsPayload: Record<string, unknown>) {
  const { sessionKey, ...options } = optionsPayload
  if (!sessionKey || typeof sessionKey !== 'string') {
    throw new Error(SESSION_EXPIRED_MESSAGE)
  }
  const credential = await withRussianWebAuthnError(() =>
    startRegistration({
      optionsJSON: options as unknown as PublicKeyCredentialCreationOptionsJSON,
    }),
  )
  return { sessionKey, credential }
}

export async function authenticatePasskey(optionsPayload: Record<string, unknown>) {
  const { sessionKey, ...options } = optionsPayload
  if (!sessionKey || typeof sessionKey !== 'string') {
    throw new Error(SESSION_EXPIRED_MESSAGE)
  }
  const credential = await withRussianWebAuthnError(() =>
    startAuthentication({
      optionsJSON: options as unknown as PublicKeyCredentialRequestOptionsJSON,
    }),
  )
  return { sessionKey, credential }
}
