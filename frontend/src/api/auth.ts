import { setAccessToken } from '@/lib/accessToken'
import { clearWebSessionId, storeWebSessionId } from '@/lib/webSession'
import { apiFetch } from './http'
import type { User, ActiveWebSession } from '../types'

export type LoginResult =
  | { access_token: string; web_session_id?: string; requires_2fa?: false }
  | { requires_2fa: true; temp_token: string; passkey_available?: boolean; totp_available?: boolean }

/** Without the id the tab sends no heartbeat, so revoking its session in the list has no effect. */
function rememberWebSession<T extends object>(result: T): T {
  const id = (result as { web_session_id?: unknown }).web_session_id
  if (typeof id === 'string' && id) storeWebSessionId(id)
  return result
}

export async function login(username: string, password: string): Promise<LoginResult> {
  return rememberWebSession(
    await apiFetch<LoginResult>('/auth/login/json', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  )
}

export async function loginWithCaptcha(
  username: string,
  password: string,
  captchaId: string,
  captchaText: string,
): Promise<LoginResult> {
  return rememberWebSession(
    await apiFetch<LoginResult>('/auth/login/json', {
      method: 'POST',
      body: JSON.stringify({ username, password, captcha_id: captchaId, captcha_text: captchaText }),
    }),
  )
}

export async function login2FA(tempToken: string, code: string) {
  return rememberWebSession(
    await apiFetch<{ access_token: string; web_session_id?: string }>('/auth/login/2fa', {
      method: 'POST',
      body: JSON.stringify({ temp_token: tempToken, code }),
    }),
  )
}

const LOGOUT_TIMEOUT_MS = 15_000

export async function logoutApi() {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), LOGOUT_TIMEOUT_MS)
  try {
    const result = await apiFetch('/auth/logout', { method: 'POST', signal: controller.signal })
    clearWebSessionId()
    return result
  } finally {
    clearTimeout(timer)
  }
}

export async function get2FAStatus() {
  return apiFetch<{ enabled: boolean; backup_codes_remaining: number }>('/auth/2fa/status')
}

export async function setup2FA(currentPassword?: string) {
  return apiFetch<{ secret: string; otpauth_uri: string; qr_data_url: string }>('/auth/2fa/setup', {
    method: 'POST',
    body: currentPassword ? JSON.stringify({ current_password: currentPassword }) : undefined,
  })
}

export async function enable2FA(code: string, currentPassword?: string) {
  return apiFetch<{ backup_codes: string[] }>('/auth/2fa/enable', {
    method: 'POST',
    body: JSON.stringify({ code, ...(currentPassword ? { current_password: currentPassword } : {}) }),
  })
}

export async function disable2FA(code: string, currentPassword?: string) {
  return apiFetch('/auth/2fa/disable', {
    method: 'POST',
    body: JSON.stringify({ code, ...(currentPassword ? { current_password: currentPassword } : {}) }),
  })
}

export async function regenerate2FABackupCodes(code: string, currentPassword?: string) {
  return apiFetch<{ backup_codes: string[] }>('/auth/2fa/regenerate-backup-codes', {
    method: 'POST',
    body: JSON.stringify({ code, ...(currentPassword ? { current_password: currentPassword } : {}) }),
  })
}

export type PasskeyCredential = {
  id: number
  nickname: string
  created_at: string
  last_used_at: string | null
}

export async function getPasskeys() {
  return apiFetch<{ credentials: PasskeyCredential[]; count: number }>('/auth/passkeys')
}

export async function getPasskeyRegisterOptions(currentPassword?: string, totpCode?: string) {
  const body: Record<string, string> = {}
  if (currentPassword) body.current_password = currentPassword
  if (totpCode) body.totp_code = totpCode
  return apiFetch<{ options: Record<string, unknown> & { sessionKey?: string } }>(
    '/auth/passkeys/register/options',
    {
      method: 'POST',
      body: Object.keys(body).length ? JSON.stringify(body) : undefined,
    },
  )
}

export async function verifyPasskeyRegister(
  sessionKey: string,
  credential: unknown,
  nickname?: string,
  currentPassword?: string,
  totpCode?: string,
) {
  return apiFetch<PasskeyCredential>('/auth/passkeys/register/verify', {
    method: 'POST',
    body: JSON.stringify({
      session_key: sessionKey,
      credential,
      nickname,
      ...(currentPassword ? { current_password: currentPassword } : {}),
      ...(totpCode ? { totp_code: totpCode } : {}),
    }),
  })
}

export async function deletePasskey(credentialId: number, currentPassword?: string) {
  return apiFetch('/auth/passkeys/' + credentialId, {
    method: 'DELETE',
    body: currentPassword ? JSON.stringify({ current_password: currentPassword }) : undefined,
  })
}

export async function renamePasskey(credentialId: number, nickname: string) {
  return apiFetch<PasskeyCredential>('/auth/passkeys/' + credentialId, {
    method: 'PATCH',
    body: JSON.stringify({ nickname }),
  })
}

export async function getPasskeyLoginOptions(tempToken: string) {
  return apiFetch<{ options: Record<string, unknown> & { sessionKey?: string } }>(
    '/auth/login/passkey/options',
    {
      method: 'POST',
      body: JSON.stringify({ temp_token: tempToken }),
    },
  )
}

export async function verifyPasskeyLogin(tempToken: string, sessionKey: string, credential: unknown) {
  return rememberWebSession(
    await apiFetch<{ access_token: string; web_session_id?: string }>('/auth/login/passkey/verify', {
      method: 'POST',
      body: JSON.stringify({ temp_token: tempToken, session_key: sessionKey, credential }),
    }),
  )
}

export async function getCaptchaRequired() {
  return apiFetch<{ required: boolean }>('/auth/captcha/required')
}

export async function getTelegramLoginConfig() {
  return apiFetch<{
    module_enabled?: boolean
    enabled: boolean
    auth_method?: 'oidc' | 'legacy' | 'none'
    bot_username: string
    max_age_seconds?: number
    oidc_enabled?: boolean
    oidc_client_id?: string
    legacy_enabled?: boolean
    oidc_start_url?: string
  }>('/auth/telegram/config')
}

export async function getMe() {
  return apiFetch<User>('/auth/me')
}

export async function changePassword(current: string, newPassword: string) {
  const result = await apiFetch<{ message: string; access_token?: string }>('/auth/change-password', {
    method: 'POST',
    body: JSON.stringify({ current_password: current, new_password: newPassword }),
  })
  // The server ends all sessions issued before the change; keep this tab signed in with the new one.
  if (result.access_token) setAccessToken(result.access_token)
  return result
}

export async function getActiveWebSessions() {
  return apiFetch<ActiveWebSession[]>('/security/active-sessions')
}

export async function revokeActiveWebSession(sessionId: string) {
  return apiFetch(`/security/active-sessions/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
  })
}
