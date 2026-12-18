// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { IndexEntry } from '@/AppShell'

const flags = vi.hoisted(() => ({
  clients_page: true,
  user_provisioning: false,
}))

vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: (key: string) => Boolean((flags as Record<string, boolean>)[key]),
  }),
  FeatureModulesProvider: ({ children }: { children: React.ReactNode }) => children,
}))
vi.mock('@/pages/DashboardPage', () => ({
  default: () => <div>dashboard-page</div>,
}))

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

afterEach(() => {
  cleanup()
  flags.clients_page = true
  flags.user_provisioning = false
})

function renderIndex() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<IndexEntry />} />
        <Route path="/users" element={<div>users-page</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('IndexEntry: вход ведёт туда, где есть раздел', () => {
  it.each([
    { name: '«Клиенты» выключены, «Абоненты» включены → /users', clients: false, provisioning: true, target: 'users-page' },
    { name: '«Клиенты» включены → дашборд', clients: true, provisioning: true, target: 'dashboard-page' },
    { name: 'оба раздела выключены → дашборд, без петли', clients: false, provisioning: false, target: 'dashboard-page' },
  ])('$name', async ({ clients, provisioning, target }) => {
    flags.clients_page = clients
    flags.user_provisioning = provisioning

    renderIndex()

    expect(await screen.findByText(target)).toBeTruthy()
  })
})
