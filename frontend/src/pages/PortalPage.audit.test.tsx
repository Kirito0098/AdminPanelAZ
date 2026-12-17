// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import PortalPage from '@/pages/PortalPage'

const portalApi = vi.hoisted(() => ({
  fetchPublicPortalMeta: vi.fn(),
  redeemPublicPortalCode: vi.fn(),
  dismissPublicPortalBanner: vi.fn(),
}))

vi.mock('@/api/portal', () => portalApi)

const blocked = {
  status: 'blocked',
  status_label: 'Заблокирована',
  expires_at: null,
  expires_label: 'Бессрочно',
  traffic_used_bytes: 2048,
  traffic_limit_bytes: null,
  traffic_label: '2 KiB / ∞',
}

const active = {
  status: 'active',
  status_label: 'Активна',
  expires_at: '2030-01-01T00:00:00Z',
  expires_label: '29 дн. (до 01.01.2030)',
  traffic_used_bytes: 4096,
  traffic_limit_bytes: 5 * 1024 ** 3,
  traffic_label: '4 KiB / 5.00 GiB',
}

function clientMeta(overrides: Record<string, unknown> = {}) {
  return {
    kind: 'client' as const,
    node_id: 1,
    client_name: 'alice',
    brand_title: 'Подключение',
    unlock_codes_enabled: true,
    protocols: ['openvpn', 'wireguard'],
    files: [
      {
        file_id: 'f1',
        label: 'alice',
        filename: 'alice.ovpn',
        vpn_type: 'openvpn',
        download_url: 'http://panel.example/api/public/portal/tok/download?file_id=f1',
      },
      {
        file_id: 'f2',
        label: 'alice',
        filename: 'alice.conf',
        vpn_type: 'wireguard',
        download_url: 'http://panel.example/api/public/portal/tok/download?file_id=f2',
      },
    ],
    status: blocked,
    status_by_protocol: { openvpn: blocked, wireguard: active },
    ...overrides,
  }
}

afterEach(() => {
  cleanup()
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

describe('PortalPage: успешная активация и сбой обновления меты', () => {
  it('показывает успех и отдельную ошибку обновления с кнопкой «Обновить»', async () => {
    portalApi.fetchPublicPortalMeta
      .mockResolvedValueOnce(clientMeta())
      .mockRejectedValueOnce(new Error('Не удалось связаться с сервером'))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Обновлено' }))
    portalApi.redeemPublicPortalCode.mockResolvedValue({
      ok: true,
      grant_days: 7,
      protocols_applied: [],
      access_until: null,
      access_until_by_protocol: {},
    })

    renderPage()
    const input = (await screen.findByPlaceholderText('Введите код')) as HTMLInputElement
    fireEvent.change(input, { target: { value: 'ABCD-EFGH' } })
    fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))

    expect(await screen.findByText('Ключ принят')).toBeTruthy()
    expect(input.value).toBe('')
    const refreshButton = await screen.findByRole('button', { name: 'Обновить' })
    expect(screen.queryByText('Не удалось активировать ключ')).toBeNull()

    fireEvent.click(refreshButton)

    expect(await screen.findByText('Обновлено')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Обновить' })).toBeNull()
    expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(3)
  })

  it('после успешной активации не оставляет введённый код в поле', async () => {
    portalApi.fetchPublicPortalMeta.mockResolvedValue(clientMeta())
    portalApi.redeemPublicPortalCode.mockResolvedValue({
      ok: true,
      grant_days: 7,
      protocols_applied: [],
      access_until: null,
      access_until_by_protocol: {},
    })

    renderPage()
    const input = (await screen.findByPlaceholderText('Введите код')) as HTMLInputElement
    fireEvent.change(input, { target: { value: 'ABCD-EFGH' } })
    fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))

    await waitFor(() => expect(input.value).toBe(''))
    expect(screen.queryByText('Не удалось связаться с сервером')).toBeNull()
  })
})

describe('PortalPage: статус по выбранному протоколу', () => {
  it('переключает статус и трафик карточек вместе с вкладкой протокола', async () => {
    portalApi.fetchPublicPortalMeta.mockResolvedValue(clientMeta())

    renderPage()

    expect(await screen.findByText('Заблокирована')).toBeTruthy()
    expect(screen.getByText('2 KiB / ∞')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'WG/AWG 1.5' }))

    expect(screen.getByText('Активна')).toBeTruthy()
    expect(screen.getByText('4 KiB / 5.00 GiB')).toBeTruthy()
    expect(screen.queryByText('2 KiB / ∞')).toBeNull()
  })
})


describe('PortalPage: срок действия, баннер и смена токена', () => {
  it('форматирует срок из expires_at в поясе браузера, а не берёт серверную подпись', async () => {
    const dated = { ...active, expires_label: 'SERVER-UTC-LABEL' }
    portalApi.fetchPublicPortalMeta.mockResolvedValue(
      clientMeta({ status: dated, status_by_protocol: { openvpn: dated } }),
    )

    renderPage()

    expect(await screen.findByText(/^\d+ дн\. \(до \d{2}\.\d{2}\.\d{4}\)$/)).toBeTruthy()
    expect(screen.queryByText('SERVER-UTC-LABEL')).toBeNull()
  })

  it('не скрывает баннер и показывает ошибку, если сервер не подтвердил закрытие', async () => {
    portalApi.fetchPublicPortalMeta.mockResolvedValue({
      kind: 'user',
      brand_title: 'Подключение',
      unlock_codes_enabled: false,
      nodes: [],
      portal_banner: { text: 'Важное сообщение', created_at: null },
    })
    portalApi.dismissPublicPortalBanner.mockRejectedValue(new Error('Не удалось скрыть уведомление'))

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Понятно' }))

    expect(await screen.findByText('Не удалось скрыть уведомление')).toBeTruthy()
    expect(screen.getByText('Важное сообщение')).toBeTruthy()
  })

  it('после смены токена с недействительного на валидный показывает портал', async () => {
    portalApi.fetchPublicPortalMeta
      .mockRejectedValueOnce(new Error('Ссылка устарела'))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Свежий портал' }))

    render(
      <MemoryRouter initialEntries={['/p/tok-1']}>
        <Link to="/p/tok-2">другая ссылка</Link>
        <Routes>
          <Route path="/p/:token" element={<PortalPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByText('Ссылка устарела')
    fireEvent.click(screen.getByText('другая ссылка'))

    expect(await screen.findByText('Свежий портал')).toBeTruthy()
    expect(screen.queryByText('Ссылка устарела')).toBeNull()
  })

  it('не применяет ответ предыдущего токена, пришедший после ответа нового', async () => {
    let resolveFirst: (value: unknown) => void = () => {}
    portalApi.fetchPublicPortalMeta
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Новый токен' }))

    render(
      <MemoryRouter initialEntries={['/p/tok-1']}>
        <Link to="/p/tok-2">другая ссылка</Link>
        <Routes>
          <Route path="/p/:token" element={<PortalPage />} />
        </Routes>
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByText('другая ссылка'))
    expect(await screen.findByText('Новый токен')).toBeTruthy()
    resolveFirst(clientMeta({ brand_title: 'Старый токен' }))

    await waitFor(() => expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('Старый токен')).toBeNull()
    expect(screen.getByText('Новый токен')).toBeTruthy()
  })
})
