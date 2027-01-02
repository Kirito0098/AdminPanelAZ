// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PortalPage from '@/pages/PortalPage'

const portalApi = vi.hoisted(() => ({
  fetchPublicPortalMeta: vi.fn(),
  redeemPublicPortalCode: vi.fn(),
  dismissPublicPortalBanner: vi.fn(),
  PortalLinkError: class extends Error {},
}))

vi.mock('@/api/client', () => portalApi)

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

const redeemOk = {
  ok: true,
  grant_days: 7,
  protocols_applied: [],
  access_until: null,
  access_until_by_protocol: {},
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

function renderTokenSwitch() {
  return render(
    <MemoryRouter initialEntries={['/p/tok-1']}>
      <Link to="/p/tok-2">другая ссылка</Link>
      <Routes>
        <Route path="/p/:token" element={<PortalPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

function stubHttpDirectClipboard() {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
  Object.defineProperty(document, 'execCommand', { configurable: true, value: vi.fn(() => true) })
}

describe('PortalPage: успешная активация и сбой обновления меты', () => {
  it('показывает успех и отдельную ошибку обновления с кнопкой «Обновить»', async () => {
    portalApi.fetchPublicPortalMeta
      .mockResolvedValueOnce(clientMeta())
      .mockRejectedValueOnce(new Error('Не удалось связаться с сервером'))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Обновлено' }))
    portalApi.redeemPublicPortalCode.mockResolvedValue(redeemOk)

    renderPage()
    const input = (await screen.findByPlaceholderText('Введите ключ')) as HTMLInputElement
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
    portalApi.redeemPublicPortalCode.mockResolvedValue(redeemOk)

    renderPage()
    const input = (await screen.findByPlaceholderText('Введите ключ')) as HTMLInputElement
    fireEvent.change(input, { target: { value: 'ABCD-EFGH' } })
    fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))

    await waitFor(() => expect(input.value).toBe(''))
    expect(screen.queryByText('Не удалось связаться с сервером')).toBeNull()
  })
})

describe('PortalPage: статус по выбранному протоколу', () => {
  it('сохраняет доступный протокол при смене профиля и узла, иначе выбирает доступный', async () => {
    const first = clientMeta()
    const second = clientMeta({ node_id: 2, client_name: 'tablet' })
    portalApi.fetchPublicPortalMeta.mockResolvedValue({
      kind: 'user',
      brand_title: 'VPN',
      nodes: [
        { node_id: 1, label: 'East', clients: [first, clientMeta({ client_name: 'phone' })] },
        { node_id: 2, label: 'West', clients: [
          second,
          { ...second, client_name: 'laptop', protocols: ['openvpn'], files: second.files.slice(0, 1) },
        ] },
      ],
    })
    renderPage()
    const button = (name: string) => screen.getByRole('button', { name })
    fireEvent.click(await screen.findByRole('button', { name: 'WireGuard' }))
    for (const name of ['phone', 'West']) {
      fireEvent.click(button(name))
      expect(button('WireGuard').getAttribute('aria-pressed')).toBe('true')
    }
    fireEvent.click(button('laptop'))
    fireEvent.click(button('tablet'))
    expect(button('OpenVPN').getAttribute('aria-pressed')).toBe('true')
  })

  it('поздний ответ после активации не возвращает предыдущий узел', async () => {
    const meta = {
      kind: 'user',
      brand_title: 'VPN',
      unlock_codes_enabled: true,
      nodes: [
        { node_id: 1, label: 'East', clients: [clientMeta()] },
        { node_id: 2, label: 'West', clients: [clientMeta({ node_id: 2, client_name: 'tablet' })] },
      ],
    }
    let finish!: (value: unknown) => void
    portalApi.fetchPublicPortalMeta.mockResolvedValueOnce(meta)
      .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    portalApi.redeemPublicPortalCode.mockResolvedValueOnce(redeemOk)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'WireGuard' }))
    fireEvent.change(screen.getByPlaceholderText('Введите ключ'), { target: { value: 'ABCD-EFGH' } })
    fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))
    await waitFor(() => expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(2))
    fireEvent.click(screen.getByRole('button', { name: 'West' }))
    await act(async () => { finish({ ...meta, brand_title: 'Refreshed' }) })
    expect(await screen.findByText('Refreshed')).toBeTruthy()
    for (const name of ['West', 'WireGuard']) {
      expect(screen.getByRole('button', { name }).getAttribute('aria-pressed')).toBe('true')
    }
  })

  it('переключает статус и трафик карточек вместе с вкладкой протокола', async () => {
    portalApi.fetchPublicPortalMeta.mockResolvedValue(clientMeta())

    renderPage()

    expect(await screen.findByText('Заблокирована')).toBeTruthy()
    expect(screen.getByText('2 KiB / ∞')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'WireGuard' }))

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

    renderTokenSwitch()
    await screen.findByText('Ссылка устарела')
    fireEvent.click(screen.getByText('другая ссылка'))

    expect(await screen.findByText('Свежий портал')).toBeTruthy()
    expect(screen.queryByText('Ссылка устарела')).toBeNull()
  })

  it.each([
    {
      name: 'resolve',
      stale: clientMeta({ brand_title: 'Старый токен' }),
      staleText: /Старый токен/,
    },
    {
      name: 'reject',
      stale: new Error('Поздняя ошибка старого токена'),
      staleText: /Поздняя ошибка старого токена/,
    },
  ])(
    'не применяет $name позднего ручного refresh предыдущего токена после смены токена',
    async ({ name, stale, staleText }) => {
      let resolveRefresh: (value: unknown) => void = () => {}
      let rejectRefresh: (err: unknown) => void = () => {}
      portalApi.fetchPublicPortalMeta
        .mockResolvedValueOnce(clientMeta({ brand_title: 'Токен A' }))
        .mockRejectedValueOnce(new Error('Не удалось обновить'))
        .mockImplementationOnce(
          () => new Promise((resolve, reject) => {
            resolveRefresh = resolve
            rejectRefresh = reject
          }),
        )
        .mockResolvedValueOnce(clientMeta({ brand_title: 'Токен B' }))
      portalApi.redeemPublicPortalCode.mockResolvedValue(redeemOk)

      renderTokenSwitch()
      await screen.findByText('Токен A')
      fireEvent.change(screen.getByPlaceholderText('Введите ключ'), { target: { value: 'ABCD-EFGH' } })
      fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Обновить' }))
      await waitFor(() => expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(3))

      fireEvent.click(screen.getByText('другая ссылка'))
      expect(await screen.findByText('Токен B')).toBeTruthy()
      await act(async () => {
        if (name === 'resolve') resolveRefresh(stale)
        else rejectRefresh(stale)
        await Promise.resolve()
      })

      expect(screen.queryByText(staleText)).toBeNull()
      expect(screen.getByText('Токен B')).toBeTruthy()
      expect(screen.queryByRole('button', { name: 'Обновить' })).toBeNull()
    },
  )

  it('не применяет поздний ответ redeem предыдущего токена после смены токена', async () => {
    let resolveRedeem: (value: unknown) => void = () => {}
    portalApi.fetchPublicPortalMeta
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Токен A' }))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Токен B' }))
    portalApi.redeemPublicPortalCode.mockImplementationOnce(
      () => new Promise((resolve) => { resolveRedeem = resolve }),
    )

    renderTokenSwitch()
    await screen.findByText('Токен A')
    fireEvent.change(screen.getByPlaceholderText('Введите ключ'), { target: { value: 'ABCD-EFGH' } })
    fireEvent.click(screen.getByRole('button', { name: 'Активировать ключ' }))
    await waitFor(() => expect(portalApi.redeemPublicPortalCode).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByText('другая ссылка'))
    expect(await screen.findByText('Токен B')).toBeTruthy()
    expect(screen.queryByText('Проверка…')).toBeNull()
    await act(async () => {
      resolveRedeem({
        ok: true,
        grant_days: 7,
        protocols_applied: ['openvpn'],
        access_until: '2030-01-08T12:30:00',
        access_until_by_protocol: { openvpn: '2030-01-08T12:30:00' },
      })
      await Promise.resolve()
    })

    expect(screen.queryByText(/Ключ принят/)).toBeNull()
    expect(screen.getByText('Токен B')).toBeTruthy()
    expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(2)
  })

  it.each(['resolve', 'reject'] as const)(
    'не скрывает и не ломает баннер нового токена при %s позднего dismiss предыдущего',
    async (outcome) => {
      let resolveDismiss: (value: unknown) => void = () => {}
      let rejectDismiss: (err: unknown) => void = () => {}
      portalApi.fetchPublicPortalMeta
        .mockResolvedValueOnce({
          kind: 'user',
          brand_title: 'Подключение',
          unlock_codes_enabled: false,
          nodes: [],
          closed_access: null,
          portal_banner: { text: 'Старое уведомление', created_at: null },
        })
        .mockResolvedValueOnce({
          kind: 'user',
          brand_title: 'Подключение',
          unlock_codes_enabled: false,
          nodes: [],
          closed_access: null,
          portal_banner: { text: 'Новое уведомление', created_at: null },
        })
      portalApi.dismissPublicPortalBanner.mockImplementationOnce(
        () => new Promise((resolve, reject) => {
          resolveDismiss = resolve
          rejectDismiss = reject
        }),
      )

      renderTokenSwitch()
      await screen.findByText('Старое уведомление')
      fireEvent.click(screen.getByRole('button', { name: 'Понятно' }))
      fireEvent.click(screen.getByText('другая ссылка'))
      expect(await screen.findByText('Новое уведомление')).toBeTruthy()

      await act(async () => {
        if (outcome === 'resolve') resolveDismiss(undefined)
        else rejectDismiss(new Error('Поздняя ошибка уведомления'))
        await Promise.resolve()
      })

      if (outcome === 'reject') {
        expect(screen.queryByText(/Поздняя ошибка уведомления/)).toBeNull()
      }
      expect(screen.getByText('Новое уведомление')).toBeTruthy()
    },
  )

  it('не применяет ответ предыдущего токена, пришедший после ответа нового', async () => {
    let resolveFirst: (value: unknown) => void = () => {}
    portalApi.fetchPublicPortalMeta
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValueOnce(clientMeta({ brand_title: 'Новый токен' }))

    renderTokenSwitch()
    fireEvent.click(screen.getByText('другая ссылка'))
    expect(await screen.findByText('Новый токен')).toBeTruthy()
    resolveFirst(clientMeta({ brand_title: 'Старый токен' }))

    await waitFor(() => expect(portalApi.fetchPublicPortalMeta).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('Старый токен')).toBeNull()
    expect(screen.getByText('Новый токен')).toBeTruthy()
  })
})

describe('PortalPage copy via HTTP direct', () => {
  const clipboardMeta = {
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
  }

  beforeEach(() => {
    stubHttpDirectClipboard()
    portalApi.fetchPublicPortalMeta.mockResolvedValue(clipboardMeta)
  })

  afterEach(() => {
    Reflect.deleteProperty(window, 'isSecureContext')
    Reflect.deleteProperty(navigator, 'clipboard')
    Reflect.deleteProperty(document, 'execCommand')
  })

  it.each([
    { name: 'portal link', openFile: false, title: 'Скопировать ссылку портала' },
    { name: 'profile file link', openFile: true, title: 'Скопировать ссылку на файл' },
  ])('copies the $name with the execCommand fallback outside a secure context', async ({ openFile, title }) => {
    renderPage()
    if (openFile) fireEvent.click(await screen.findByText('Получить файл'))
    fireEvent.click(await screen.findByTitle(title))

    await waitFor(() => expect(document.execCommand).toHaveBeenCalledWith('copy'))
  })
})
