// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BellNotifyMatrix from './BellNotifyMatrix'
import type { BellNotifyAdmin } from '@/api/notifications'

const api = vi.hoisted(() => ({
  fetchBellNotifyAdmins: vi.fn(),
  saveBellNotifyAdmin: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
const replica = vi.hoisted(() => ({ readonly: false }))
const center = vi.hoisted(() => ({ refetchAll: vi.fn() }))

vi.mock('@/api/notifications', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/NotificationCenterContext', () => ({
  useNotificationCenter: () => center,
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({
  useHaReplicaReadonly: () => replica.readonly,
}))

const admin: BellNotifyAdmin = {
  user_id: 1,
  username: 'root',
  categories: { requests: true, security: true, nodes: true, services: true, tasks: true },
}

beforeEach(() => {
  replica.readonly = false
  api.fetchBellNotifyAdmins.mockResolvedValue([admin])
  api.saveBellNotifyAdmin.mockImplementation(
    async (userId: number, categories: BellNotifyAdmin['categories']) => ({
      user_id: userId,
      username: 'root',
      categories,
    }),
  )
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('BellNotifyMatrix: HA-реплика', () => {
  it('блокирует переключатели и не отправляет сохранение на реплике', async () => {
    replica.readonly = true
    render(<BellNotifyMatrix />)
    await screen.findAllByText('root')

    const switches = screen.getAllByRole('switch')
    expect(switches.length).toBeGreaterThan(0)
    expect(switches.every((item) => (item as HTMLButtonElement).disabled)).toBe(true)

    fireEvent.click(switches[0])
    expect(api.saveBellNotifyAdmin).not.toHaveBeenCalled()
  })
})

describe('BellNotifyMatrix: сохранение и терминология', () => {
  it('называет категорию «Узлы» и показывает тост после сохранения', async () => {
    render(<BellNotifyMatrix />)
    await screen.findAllByText('root')

    expect(screen.getAllByText('Узлы').length).toBeGreaterThan(0)
    expect(screen.queryByText('Серверы')).toBeNull()

    const nodesSwitch = screen.getAllByRole('switch', { name: 'root: Узлы' })[0]
    fireEvent.click(nodesSwitch)

    await waitFor(() => expect(api.saveBellNotifyAdmin).toHaveBeenCalledTimes(1))
    expect(api.saveBellNotifyAdmin).toHaveBeenCalledWith(1, { ...admin.categories, nodes: false })
    expect(notif.success).toHaveBeenCalledWith('Подписка сохранена')
    expect(center.refetchAll).toHaveBeenCalledTimes(1)
  })
})
