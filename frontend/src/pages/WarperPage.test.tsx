// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WarperPage from '@/pages/WarperPage'
import { INSTALL_CMD } from '@/components/warper/utils'
import type { WarperDomainsResponse } from '@/types'

const api = vi.hoisted(() => ({
  getWarperDomains: vi.fn<() => Promise<WarperDomainsResponse>>(async () => ({
    domains: [],
    user_text: '',
    lists: { gemini: false, chatgpt: false },
  })),
  getWarperHealth: vi.fn<() => Promise<unknown>>(),
  getWarperStatus: vi.fn(async () => ({})),
  getWarperTraffic: vi.fn(async () => ({ data: {} })),
  postWarperToggle: vi.fn(async () => ({ message: 'ok' })),
}))

const auth = vi.hoisted(() => ({ role: 'admin' }))
const ha = vi.hoisted(() => ({
  activeNodeHa: null as null | {
    role: string
    primary_node_name?: string
    group_name?: string
    shared_domain?: string
  },
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNode: { id: 1, name: 'node-1', is_local: true },
    activeNodeHa: ha.activeNodeHa,
    loading: false,
  }),
}))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: auth.role } }),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/components/warper/WarperHero', () => ({ default: () => null }))
vi.mock('@/components/warper/OverviewCards', () => ({
  default: ({ domainCount }: { domainCount: number | null }) => (
    <div data-testid="overview-domain-count">{domainCount ?? '—'}</div>
  ),
}))
vi.mock('@/components/warper/DomainsTab', () => ({ default: () => null }))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

beforeEach(() => {
  vi.clearAllMocks()
  auth.role = 'admin'
  ha.activeNodeHa = null
})

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter>
      <WarperPage />
    </MemoryRouter>,
  )
}

describe('WarperPage: health не получен', () => {
  it('не утверждает «AZ-WARP не установлен» и не печатает root-команду установки', async () => {
    api.getWarperHealth.mockRejectedValue(new Error('Агент узла не ответил'))

    renderPage()

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Управление недоступно')).toBeNull()
    expect(document.body.textContent ?? '').not.toContain(INSTALL_CMD)
  })

  it('«Повторить» перезапрашивает health', async () => {
    api.getWarperHealth
      .mockRejectedValueOnce(new Error('Агент узла не ответил'))
      .mockResolvedValueOnce({ installed: false, active: false, conflict_antizapret_warp: false })

    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('Управление недоступно')).toBeTruthy()
    expect(api.getWarperHealth).toHaveBeenCalledTimes(2)
  })

  it('настоящее «не установлено» по-прежнему показывает команду установки', async () => {
    api.getWarperHealth.mockResolvedValue({ installed: false, active: false, conflict_antizapret_warp: false })

    renderPage()

    expect(await screen.findByText('Управление недоступно')).toBeTruthy()
    expect(document.body.textContent ?? '').toContain(INSTALL_CMD)
  })
})

describe('WarperPage: роль', () => {
  it('не-администратор получает редирект, а не пустую оболочку с 403', async () => {
    auth.role = 'user'

    render(
      <MemoryRouter initialEntries={['/warper']}>
        <Routes>
          <Route path="/warper" element={<WarperPage />} />
          <Route path="/" element={<div>home</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getWarperHealth).not.toHaveBeenCalled()
  })
})

describe('WarperPage: HA-реплика', () => {
  it('показывает баннер «только просмотр»', async () => {
    ha.activeNodeHa = {
      role: 'replica',
      primary_node_name: 'node-primary',
      group_name: 'grp',
      shared_domain: 'domain',
    }
    api.getWarperHealth.mockResolvedValue({ installed: true, active: true, conflict_antizapret_warp: false })

    renderPage()

    expect(await screen.findByText(/только просмотр/i)).toBeTruthy()
  })
})

describe('WarperPage: частичный отказ загрузки', () => {
  it('показывает предупреждение при отказе статуса и даёт повторить', async () => {
    api.getWarperHealth.mockResolvedValue({ installed: true, active: true, conflict_antizapret_warp: false })
    api.getWarperStatus.mockRejectedValueOnce(new Error('Агент узла не ответил'))

    renderPage()

    expect(await screen.findByText(/Агент узла не ответил/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    await waitFor(() => expect(api.getWarperStatus).toHaveBeenCalledTimes(2))
  })

  it('показывает предупреждение при отказе трафика', async () => {
    api.getWarperHealth.mockResolvedValue({ installed: true, active: true, conflict_antizapret_warp: false })
    api.getWarperTraffic.mockRejectedValueOnce(new Error('Таймаут трафика'))

    renderPage()

    expect(await screen.findByText(/Таймаут трафика/)).toBeTruthy()
  })
})

describe('WarperPage: счётчик доменов', () => {
  it('считает пользовательские строки, а не элементы встроенных списков', async () => {
    api.getWarperHealth.mockResolvedValue({ installed: true, active: true, conflict_antizapret_warp: false })
    api.getWarperDomains.mockResolvedValueOnce({
      user_text: '# Пользовательские домены:\nb.com\nc.com\n',
      domains: [
        { domain: 'b.com', type: 'user' },
        { domain: 'c.com', type: 'user' },
        { domain: 'gemini.example', type: 'gemini' },
        { domain: 'chatgpt.example', type: 'chatgpt' },
      ],
      lists: { gemini: true, chatgpt: true },
    })

    renderPage()

    await waitFor(() =>
      expect(screen.getByTestId('overview-domain-count').textContent).toBe('2'),
    )
  })
})
