# API CLIENT LAYER

One module per backend domain, one transport core, one barrel. All JSON traffic flows through here; components never call `fetch` directly (only exception: the three public portal endpoints in `portal.ts`).

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Add an endpoint | create `api/<domain>.ts` (or extend existing); re-export from `client.ts` |
| Change transport/auth/refresh | `http.ts` (highest blast radius; tests: `httpAuth.test.ts`, `httpRefreshLock.test.ts`) |
| Add an SSE stream | `streamTicket.ts`; register the stream name (monitoring, warper_update, awg2_install, server_monitor, notifications) |
| Global types | `../types` inside `api/`, `@/types` elsewhere |

## CONVENTIONS
- `client.ts` = public barrel: re-exports `ApiError` + `export *` from 22 endpoint modules (auth, configs, nodes, monitoring, settings, maintenance, routing, tasks, traffic, editFiles, vpnAccess, unlockCodes, warper, awg2, logs, serverMonitor, streamTicket, portal, openvpnBufferGuard, dnsAaaa, dnsServers, openVpnTuning). New endpoint modules MUST be added here; consumers import from `@/api/client` (119 files).
- `http.ts` core: `apiFetch<T>(path, init?, retry=true)`, `apiFetchResponse`, `apiFetchAtBase`, `refreshAccessToken`, `setApiTransport`, `API_BASE`. `apiFetch` has ~399 references; do not add a parallel primitive.
- Transport abstraction `setApiTransport`: panel transport adds `X-Web-Session-Id`, `X-Client-Timezone`, expected-node header, `credentials: 'include'`, refresh-on-401 once; Mini App swaps its own transport via `setApiTransport` (it sends the expected-node header too, from `getTgNodes`/`activateTgNode`).
- Refresh-on-401: once per request, skipped for `/auth/login|logout|refresh` and node-agent `node_auth` errors; cross-tab refresh serialized with Web Locks (`az-auth-refresh`, 20 s).
- Query strings built with `URLSearchParams` / `encodeURIComponent`; types imported from `../types`.
- `apiFetchAtBase` is the Mini App path (`tg-mini/api.ts`); portal public endpoints bypass auth by design.

## ANTI-PATTERNS
- Never attach the bearer token to an EventSource URL: get a short-lived ticket (`POST /stream-ticket`) and open with `?ticket=`.
- Never hardcode a transport, base URL, or second fetch wrapper.
- `node_auth` failures (agent API key) are NOT session expiry — keep cookie and token, surface as node error.
- No `any`, no direct `fetch` outside `http.ts` and the sanctioned portal endpoints.

## INVENTORY NOTES
- 26 endpoint modules live here; `@/api/notifications` and `@/api/messages` are NOT in the barrel and are imported directly. `users.ts` is in the barrel: users CRUD (`getUsers`/`createUser`/`updateUser`), settings-domain (`/settings/user-vpn-visibility-default`, `self-service`, `user-grace`) live in `settings.ts`, `getGeoIpStatus` in `maintenance.ts`, `getRouteBudget` in `routing.ts`.
- Tests in scope: `httpAuth.test.ts`, `httpRefreshLock.test.ts`, `streamTicket.test.ts` (mock `fetch`/`navigator.locks`, `vi.resetModules()` to simulate tabs).

## HOTSPOTS
- `http.ts` 281 lines — auth, refresh lock, node-scope, error normalization in one transport.
- `maintenance.ts` 385 (~50 endpoints), `users.ts` 353 (~35), `warper.ts` 308, `settings.ts` 291, `nodes.ts` 289, `routing.ts` 247.
