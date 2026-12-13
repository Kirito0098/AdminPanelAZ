// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Awg2Page from '@/pages/Awg2Page'

const api = vi.hoisted(() => ({
  getAwg2Health: vi.fn(async () => ({ installed: true })),
  getAwg2Status: vi.fn(async () => ({ installed: true })),
}))

const auth = vi.hoisted(() => ({ role: 'user' }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: { id: 1, name: 'node-1', is_local: true }, loading: false }),
}))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))
vi.mock('@/components/awg2/Awg2Hero', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2OverviewCards', () => ({ default: () => null }))
vi.mock('@/components/awg2/ObfuscationTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/BackupTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2HelpStub', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2InstallPrompt', () => ({ default: () => null }))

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

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/protocols/awg2']}>
      <Routes>
        <Route path="/protocols/awg2" element={<Awg2Page />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Awg2Page: роль', () => {
  it('не-администратор получает редирект на главную и не делает admin-запросов', async () => {
    renderPage()

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getAwg2Health).not.toHaveBeenCalled()
  })
})
