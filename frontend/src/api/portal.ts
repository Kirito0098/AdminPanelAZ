import { apiFetch, SERVER_UNREACHABLE_MESSAGE } from './http'
import { apiBase } from '@/lib/panelBase'
import type { PortalAppLinks } from '@/lib/portalAppDownloads'
import type { ClosedAccessView, PortalLinkResponse } from '@/types'

export interface PortalFileMeta {
  file_id: string
  label: string
  filename: string
  vpn_type: string
  download_url: string
  openvpn_import_url?: string
  /** Имя клиента-владельца файла; нет у старого бэкенда. */
  client_name?: string
  /** Транспорт OpenVPN-профиля; нет у старого бэкенда и у не-OpenVPN файлов. */
  transport?: 'both' | 'udp' | 'tcp'
}

interface PortalStatusMeta {
  status: 'active' | 'expired' | 'blocked' | string
  status_label: string
  expires_at: string | null
  expires_label: string
  traffic_used_bytes: number
  traffic_limit_bytes: number | null
  traffic_label: string
}

export interface PortalClientEntry {
  node_id: number
  client_name: string
  protocols: string[]
  files: PortalFileMeta[]
  status?: PortalStatusMeta
  status_by_protocol?: Record<string, PortalStatusMeta>
}

export interface PortalNodeEntry {
  node_id: number
  label: string
  clients: PortalClientEntry[]
}

interface ClientPortalMetaResponse extends PortalClientEntry {
  kind?: 'client'
  servers_unavailable?: boolean
  brand_title: string
  unlock_codes_enabled: boolean
  /** Переопределения ссылок на приложения из настроек панели (Fider #41). */
  app_links?: PortalAppLinks
}

export interface PortalBanner {
  text: string
  created_at: string | null
}

interface UserPortalMetaResponse {
  kind: 'user'
  brand_title: string
  unlock_codes_enabled: boolean
  /** Переопределения ссылок на приложения из настроек панели (Fider #41). */
  app_links?: PortalAppLinks
  /** Состояние закрытого доступа (спека 7.4); null — доступ открыт. */
  closed_access: ClosedAccessView | null
  /** Состояние подписки из базы панели: известно и без ответа серверов. */
  access?: PortalStatusMeta
  /** Часть серверов не ответила, их профилей в списке нет. */
  servers_unavailable?: boolean
  /** Баннер портала (Stage 4) — уведомление о массовой операции с серверами. */
  portal_banner: PortalBanner | null
  nodes: PortalNodeEntry[]
}

export type PortalMetaResponse = ClientPortalMetaResponse | UserPortalMetaResponse

interface PortalRedeemResponse {
  ok: boolean
  grant_days: number
  protocols_applied: string[]
  access_until: string | null
  access_until_by_protocol?: Record<string, string | null>
}

export async function createPortalLink(clientName: string) {
  return apiFetch<PortalLinkResponse>(`/portal/clients/${encodeURIComponent(clientName)}/link`, {
    method: 'POST',
  })
}

export async function rotatePortalLink(clientName: string) {
  return apiFetch<PortalLinkResponse>(`/portal/clients/${encodeURIComponent(clientName)}/rotate`, {
    method: 'POST',
  })
}

export async function revokePortalLink(clientName: string) {
  return apiFetch<{ ok: boolean; client_name: string }>(
    `/portal/clients/${encodeURIComponent(clientName)}/revoke`,
    { method: 'POST' },
  )
}

export async function getUserPortalLink(userId: number) {
  return apiFetch<PortalLinkResponse>(`/portal/users/${userId}/link`)
}

export async function createUserPortalLink(userId: number) {
  return apiFetch<PortalLinkResponse>(`/portal/users/${userId}/link`, {
    method: 'POST',
  })
}

export async function rotateUserPortalLink(userId: number) {
  return apiFetch<PortalLinkResponse>(`/portal/users/${userId}/rotate`, {
    method: 'POST',
  })
}

/** Публичные вызовы портала без auth: сетевой обрыв приводим к русскому тексту. */
async function publicFetch(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(`${apiBase}${path}`, init)
  } catch {
    throw new Error(SERVER_UNREACHABLE_MESSAGE)
  }
}

/** Сервер ответил, что ссылки нет или она отозвана: повторять бесполезно, нужна новая. */
export class PortalLinkError extends Error {}

async function publicFetchJson<T>(path: string, init: RequestInit, fallback: string): Promise<T> {
  const res = await publicFetch(path, init)
  if (!res.ok) {
    let detail = fallback
    try {
      const body = await res.json()
      if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : fallback
    } catch {
      /* ignore */
    }
    throw [403, 404, 410].includes(res.status) ? new PortalLinkError(detail) : new Error(detail)
  }
  return (await res.json()) as T
}

/** Public portal meta — called from /p/:token without auth. */
export async function fetchPublicPortalMeta(token: string) {
  return publicFetchJson<PortalMetaResponse>(
    `/public/portal/${encodeURIComponent(token)}`,
    { headers: { Accept: 'application/json' } },
    'Не удалось загрузить страницу',
  )
}

export async function redeemPublicPortalCode(token: string, code: string) {
  return publicFetchJson<PortalRedeemResponse>(
    `/public/portal/${encodeURIComponent(token)}/redeem`,
    {
      method: 'POST',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ code }),
    },
    'Не удалось активировать ключ',
  )
}

/** Скрыть баннер портала (Stage 4) — уведомление о массовой операции с серверами. */
export async function dismissPublicPortalBanner(token: string) {
  const res = await publicFetch(
    `/public/portal/${encodeURIComponent(token)}/banner/dismiss`,
    { method: 'POST', headers: { Accept: 'application/json' } },
  )
  if (!res.ok) {
    throw new Error('Не удалось скрыть уведомление')
  }
}

interface PortalAppLinksState {
  /** Переопределения админа (пустая ячейка = официальная ссылка). */
  links: PortalAppLinks
  /** Официальные ссылки для плейсхолдеров карточки настроек. */
  defaults: PortalAppLinks
  warnings: string[]
}

export async function getPortalAppLinks() {
  return apiFetch<PortalAppLinksState>('/portal/app-links')
}

export async function updatePortalAppLinks(links: PortalAppLinks) {
  return apiFetch<PortalAppLinksState>('/portal/app-links', {
    method: 'PUT',
    body: JSON.stringify({ links }),
  })
}
