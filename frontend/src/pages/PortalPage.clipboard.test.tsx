// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import PortalPage from '@/pages/PortalPage'

const portalApi = vi.hoisted(() => ({
  fetchPublicPortalMeta: vi.fn(async () => ({
    kind: 'client' as const,
    node_id: 1,
    client_name: 'work',
    brand_title: 'Подключение',
    unlock_codes_enabled: false,
    protocols: ['wireguard'],
    files: [
      {
        file_id: 'f_1',
        label: 'WG-work.conf',
        filename: 'WG-AZ-work.conf',
        vpn_type: 'wireguard',
        download_url: 'http://panel.example/api/public/portal/tok-1/download?file_id=f_1',
      },
    ],
    status: {
      status: 'active',
      status_label: 'Активна',
      expires_at: null,
      expires_label: 'Бессрочно',
      traffic_used_bytes: 0,
      traffic_limit_bytes: null,
      traffic_label: '0 B / ∞',
    },
  })),
  redeemPublicPortalCode: vi.fn(),
  dismissPublicPortalBanner: vi.fn(),
}))

vi.mock('@/api/portal', () => portalApi)

function stubHttpDirectClipboard() {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
  Object.defineProperty(document, 'execCommand', { configurable: true, value: vi.fn(() => true) })
}

afterEach(() => {
  cleanup()
  Reflect.deleteProperty(window, 'isSecureContext')
  Reflect.deleteProperty(navigator, 'clipboard')
  Reflect.deleteProperty(document, 'execCommand')
  vi.clearAllMocks()
})

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/p/tok-1']}>
      <Routes>
        <Route path="/p/:token" element={<PortalPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('PortalPage copy via HTTP direct', () => {
  it('copies the portal link with the execCommand fallback outside a secure context', async () => {
    stubHttpDirectClipboard()
    renderPage()

    const button = await screen.findByTitle('Скопировать ссылку портала')
    fireEvent.click(button)

    expect(await screen.findByText('Ссылка скопирована')).toBeTruthy()
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })

  it('copies a profile file link with the execCommand fallback outside a secure context', async () => {
    stubHttpDirectClipboard()
    renderPage()

    fireEvent.click(await screen.findByText('Получить профиль'))
    const copyButton = await screen.findByTitle('Скопировать ссылку на файл')
    fireEvent.click(copyButton)

    await waitFor(() => {
      expect(screen.getByText('Ссылка на файл скопирована')).toBeTruthy()
    })
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })
})
