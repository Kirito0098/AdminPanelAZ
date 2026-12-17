declare global {
  interface Window {
    __PANEL_ACCESS_PATH__?: string
  }
}

const RESERVED_ACCESS_PATH_PREFIXES = ['/api', '/assets', '/.well-known', '/metrics', '/robots.txt', '/p']
const ACCESS_PATH_SEGMENT_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*$/

function canonicalAccessPath(raw: string | undefined | null): { value: string; valid: boolean } {
  const trimmed = (raw ?? '').trim()
  if (!trimmed || trimmed === '/') return { value: '', valid: true }
  if (trimmed.includes('//')) return { value: '', valid: false }
  if (/[?#:.]/.test(trimmed)) return { value: '', valid: false }
  const withSlash = trimmed.startsWith('/') ? trimmed : `/${trimmed}`
  const value = withSlash.replace(/\/+$/, '')
  if (!value) return { value: '', valid: false }
  const segments = value.slice(1).split('/')
  if (!segments.every((segment) => ACCESS_PATH_SEGMENT_RE.test(segment))) {
    return { value: '', valid: false }
  }
  if (
    RESERVED_ACCESS_PATH_PREFIXES.some(
      (reserved) => value === reserved || value.startsWith(`${reserved}/`),
    )
  ) {
    return { value: '', valid: false }
  }
  return { value, valid: true }
}

function normalizeAccessPath(raw: string | undefined | null): string {
  return canonicalAccessPath(raw).value
}

export function isValidAccessPath(raw: string | undefined | null): boolean {
  return canonicalAccessPath(raw).valid
}

export function normalizeAccessPathInput(raw: string | undefined | null): string {
  return normalizeAccessPath(raw)
}

export function apiBaseForAccessPath(path: string | undefined | null): string {
  const normalized = normalizeAccessPath(path)
  return normalized ? `${normalized}/api` : '/api'
}

const TG_MINI_PATH_RE = /^(.*)\/api\/tg-mini(?:\/|$)/

function resolveAccessPath(input: {
  pathname?: string
  injected?: string | null
  viteEnv?: string | null
}): string {
  const pathname = input.pathname || ''
  if (pathname === '/p' || pathname.startsWith('/p/')) {
    return ''
  }
  if (input.injected) {
    return normalizeAccessPath(input.injected)
  }
  const match = pathname.match(TG_MINI_PATH_RE)
  if (match) {
    return normalizeAccessPath(match[1] || '')
  }
  return normalizeAccessPath(input.viteEnv)
}

function readAccessPath(): string {
  if (typeof window !== 'undefined') {
    return resolveAccessPath({
      pathname: window.location.pathname || '',
      injected: window.__PANEL_ACCESS_PATH__,
      viteEnv: import.meta.env.VITE_ACCESS_PATH as string | undefined,
    })
  }
  return resolveAccessPath({
    pathname: '',
    injected: undefined,
    viteEnv: import.meta.env.VITE_ACCESS_PATH as string | undefined,
  })
}

const accessPath = readAccessPath()
export const routerBasename = accessPath || undefined
export const apiBase = accessPath ? `${accessPath}/api` : '/api'

export function publicApiUrl(path: string): string {
  const normalized = path.startsWith('/') ? path : `/${path}`
  return `${window.location.origin}${apiBase}${normalized}`
}
