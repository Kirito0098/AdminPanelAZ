// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 0) {
      super(message)
      this.status = status
    }
  },
  getAwg2Health: vi.fn(),
  getAwg2Status: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNode: { id: 1, name: 'vpn-1', is_local: true },
    loading: false,
  }),
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))
vi.mock('@/components/awg2/Awg2Hero', () => ({ default: () => <div>hero</div> }))
vi.mock('@/components/awg2/Awg2OverviewCards', () => ({
  default: ({ status }: { status: unknown }) => (
    <div data-testid="overview" data-status={status ? 'loaded' : 'missing'} />
  ),
}))
vi.mock('@/components/awg2/BackupTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2HelpStub', () => ({ default: () => null }))
vi.mock('@/components/awg2/Awg2InstallPrompt', () => ({ default: () => null }))
vi.mock('@/components/awg2/ObfuscationTab', () => ({ default: () => null }))
vi.mock('@/components/awg2/RoutesTab', () => ({ default: () => null }))
vi.mock('@/components/dashboard/HaReplicaBanner', () => ({ default: () => null }))
vi.mock('@/components/ui/tabs', () => ({
  Tabs: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  TabsList: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  TabsTrigger: ({ children }: { children: ReactNode }) => <button type="button">{children}</button>,
  TabsContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}))

import Awg2Page from './Awg2Page'

beforeEach(() => {
  api.getAwg2Health.mockReset()
  api.getAwg2Status.mockReset()
})

afterEach(cleanup)

describe('Awg2Page: ошибка статуса слоя', () => {
  it('показывает предупреждение, если статус не получен после успешного health', async () => {
    api.getAwg2Health.mockResolvedValue({ installed: true })
    api.getAwg2Status.mockRejectedValue(new Error('Агент узла недоступен'))
    render(<Awg2Page />)

    expect(await screen.findByText('Не удалось получить статус слоя')).toBeTruthy()
    expect(screen.getByText('Агент узла недоступен')).toBeTruthy()
    expect(screen.queryByText('Ошибка загрузки')).toBeNull()
  })

  it('при 409 перечитывает health, а не оставляет статус без объяснения', async () => {
    api.getAwg2Health
      .mockResolvedValueOnce({ installed: true })
      .mockResolvedValueOnce({ installed: false })
    api.getAwg2Status.mockRejectedValue(new api.ApiError('AZ-AWG2 не установлен', 409))
    render(<Awg2Page />)

    await waitFor(() => expect(api.getAwg2Health).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText('Не удалось получить статус слоя')).toBeNull())
  })
})
