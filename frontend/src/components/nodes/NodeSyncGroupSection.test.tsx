// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodeSyncGroupSection from './NodeSyncGroupSection'
import type { Node, NodeSyncGroup } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  applyNodeSyncGroupSharedDomain: vi.fn(),
  createNodeSyncGroup: vi.fn(),
  deleteNodeSyncGroup: vi.fn(),
  getNodeSyncGroups: vi.fn(async () => [] as NodeSyncGroup[]),
  setupNodeSyncGroup: vi.fn(async () => ({ task_id: 'task-1' })),
  updateNodeSyncGroup: vi.fn(),
  verifyNodeSyncGroup: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/components/nodes/HaVerifyResultDialog', () => ({ default: () => null }))
vi.mock('@/components/nodes/HaSyncResultDialog', () => ({ default: () => null }))
vi.mock('@/hooks/useBackgroundTaskPoll', () => ({
  useBackgroundTaskPoll: () => ({
    task: null,
    polling: false,
    startPoll: vi.fn(),
  }),
}))
const interval = vi.hoisted(() => ({ mock: vi.fn() }))
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: interval.mock }))

vi.mock('@/components/ui/dialog', () => ({
  Dialog: ({ open, children }: { open: boolean; children: React.ReactNode }) =>
    open ? <div>{children}</div> : null,
  DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogHeader: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
  DialogDescription: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
  DialogFooter: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

// Выбор primary проверяется как обычный <select>: Radix Select в jsdom не выбирается.
vi.mock('@/components/ui/select', () => ({
  Select: ({
    value,
    onValueChange,
    children,
  }: {
    value: string
    onValueChange: (value: string) => void
    children: React.ReactNode
  }) => (
    <select value={value} onChange={(event) => onValueChange(event.target.value)}>
      {children}
    </select>
  ),
  SelectTrigger: () => null,
  SelectValue: () => null,
  SelectContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  SelectItem: ({ value, children }: { value: string; children?: React.ReactNode }) => (
    <option value={value}>{children ?? value}</option>
  ),
}))

function node(id: number, name: string, status: Node['status'] = 'online'): Node {
  return {
    id,
    name,
    host: `10.0.0.${id}`,
    status,
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

const nodes = [node(10, 'primary-10'), node(11, 'replica-11'), node(12, 'replica-12')]

function createdGroup(): NodeSyncGroup {
  return {
    id: 5,
    name: 'EU-HA',
    shared_domain: 'ovpn.example.com',
    primary_node_id: 11,
    replica_node_ids: [12],
    replica_node_names: ['replica-12'],
    sync_mode: 'manual_full',
    sync_status: 'unknown',
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    awaiting_first_sync: true,
  }
}

const mq = vi.hoisted(() => ({ matches: true }))

beforeEach(() => {
  mq.matches = true
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: mq.matches,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  interval.mock.mockClear()
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
  api.createNodeSyncGroup.mockReset()
  api.createNodeSyncGroup.mockResolvedValue(createdGroup())
  api.getNodeSyncGroups.mockReset()
  api.getNodeSyncGroups.mockResolvedValue([])
})

afterEach(cleanup)
function renderSection() {
  return render(<NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[]} />)
}

function primarySelect(): HTMLSelectElement {
  const select = screen
    .getAllByRole('combobox')
    .find((element) => Array.from((element as HTMLSelectElement).options).some((option) => option.value === '10'))
  if (!select) throw new Error('primary select not found')
  return select as HTMLSelectElement
}

describe('NodeSyncGroupSection: смена primary не оставляет его в репликах', () => {
  it('primary, выбранный из списка реплик, уходит из replica_node_ids при создании', async () => {
    renderSection()

    fireEvent.click(screen.getByRole('button', { name: /Создать группу/ }))

    fireEvent.change(screen.getByLabelText('Название группы'), { target: { value: 'EU-HA' } })
    fireEvent.change(screen.getByLabelText('Домен OpenVPN'), {
      target: { value: 'ovpn.example.com' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'replica-11' }))
    fireEvent.click(screen.getByRole('button', { name: 'replica-12' }))

    // primary по умолчанию 10; меняем на 11, который уже отмечен репликой.
    fireEvent.change(primarySelect(), { target: { value: '11' } })

    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'Создать' }))

    await waitFor(() => expect(api.createNodeSyncGroup).toHaveBeenCalledTimes(1))
    expect(api.createNodeSyncGroup).toHaveBeenCalledWith(
      expect.objectContaining({
        primary_node_id: 11,
        replica_node_ids: [12],
      }),
    )
  })
})

describe('NodeSyncGroupSection: формат домена до отправки', () => {
  it('показывает inline-ошибку и не даёт отправить URL вместо домена', async () => {
    renderSection()

    fireEvent.click(screen.getByRole('button', { name: /Создать группу/ }))
    fireEvent.change(screen.getByLabelText('Название группы'), { target: { value: 'EU-HA' } })
    fireEvent.change(screen.getByLabelText('Домен OpenVPN'), {
      target: { value: 'https://ovpn.example.com/' },
    })

    expect(screen.getByRole('alert')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Далее' }) as HTMLButtonElement).disabled).toBe(
      true,
    )
  })

  it('снимает запрет, когда домен исправлен', async () => {
    renderSection()

    fireEvent.click(screen.getByRole('button', { name: /Создать группу/ }))
    fireEvent.change(screen.getByLabelText('Название группы'), { target: { value: 'EU-HA' } })
    fireEvent.change(screen.getByLabelText('Домен OpenVPN'), {
      target: { value: 'https://ovpn.example.com/' },
    })
    fireEvent.change(screen.getByLabelText('Домен OpenVPN'), {
      target: { value: 'ovpn.example.com' },
    })

    expect((screen.getByRole('button', { name: 'Далее' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })
})

describe('NodeSyncGroupSection: ошибка запроса «Проверить»', () => {
  it('перечитывает группы и показывает сохранённый отчёт, если проверка успела завершиться', async () => {
    const group: NodeSyncGroup = {
      id: 5,
      name: 'EU-HA',
      shared_domain: 'ovpn.example.com',
      primary_node_id: 10,
      replica_node_ids: [11],
      replica_node_names: ['replica-11'],
      sync_mode: 'manual_full',
      sync_status: 'synced',
      last_verify_at: null,
      last_verify_result: null,
      created_at: '2026-01-01T00:00:00',
      updated_at: '2026-01-01T00:00:00',
    }
    const verified: NodeSyncGroup = {
      ...group,
      ready: true,
      last_verify_at: '2026-12-13T00:00:00',
      last_verify_result: { ready: true, mismatches: [] } as unknown as NodeSyncGroup['last_verify_result'],
    }

    api.getNodeSyncGroups.mockReset()
    api.getNodeSyncGroups.mockResolvedValue([verified])
    api.verifyNodeSyncGroup.mockReset()
    api.verifyNodeSyncGroup.mockRejectedValue(new Error('Соединение прервалось'))

    render(<NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[group]} />)

    fireEvent.click(screen.getByRole('button', { name: /Проверить/ }))

    await waitFor(() => expect(api.getNodeSyncGroups).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByText('Отчёт проверки')).toBeTruthy())
    expect(notif.error).not.toHaveBeenCalled()
    expect(notif.warning).toHaveBeenCalled()
  })
})

describe('NodeSyncGroupSection: обновление статуса из контекста и polling', () => {
  it('применяет новый initialGroups после первичного сидирования', () => {
    const group = createdGroup()
    const { rerender } = render(
      <NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[group]} />,
    )
    expect(screen.getAllByText('Сначала синхронизируйте').length).toBeGreaterThan(0)

    rerender(
      <NodeSyncGroupSection
        nodes={nodes}
        groupsLoaded
        initialGroups={[{ ...group, sync_status: 'synced', awaiting_first_sync: false }]}
      />,
    )

    expect(screen.getAllByText('Репликация: OK').length).toBeGreaterThan(0)
  })

  it('поллит группы и в ручном режиме синхронизации', () => {
    const group = createdGroup()
    render(<NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[group]} />)

    expect(interval.mock.mock.calls.some((call) => call[2]?.enabled === true)).toBe(true)
  })
})

describe('NodeSyncGroupSection: блок доменов одинаков в карточке и таблице', () => {
  const twoDomains: NodeSyncGroup = {
    id: 6,
    name: 'EU-HA',
    shared_domain: 'ovpn.example.com',
    shared_domain_wireguard: 'wg.example.com',
    primary_node_id: 10,
    replica_node_ids: [11],
    replica_node_names: ['replica-11'],
    sync_mode: 'manual_full',
    sync_status: 'synced',
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
  }

  it.each([
    { view: 'в мобильной карточке', desktop: false },
    { view: 'в таблице', desktop: true },
  ])('видит оба домена $view', ({ desktop }) => {
    mq.matches = desktop
    render(<NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[twoDomains]} />)

    expect(screen.getAllByText('ovpn.example.com').length).toBeGreaterThan(0)
    expect(screen.getAllByText('wg.example.com').length).toBeGreaterThan(0)
  })
})

describe('NodeSyncGroupSection: одна операция на все группы', () => {
  it('блокирует действия других групп, пока идёт проверка', async () => {
    const groupA: NodeSyncGroup = { ...createdGroup(), id: 5, name: 'A' }
    const groupB: NodeSyncGroup = { ...createdGroup(), id: 6, name: 'B' }
    let resolveVerify!: (value: unknown) => void
    api.verifyNodeSyncGroup.mockReset()
    api.verifyNodeSyncGroup.mockReturnValue(
      new Promise((resolve) => {
        resolveVerify = resolve
      }),
    )

    render(
      <NodeSyncGroupSection
        nodes={nodes}
        groupsLoaded
        initialGroups={[groupA, groupB]}
      />,
    )

    const verifyButtons = screen.getAllByRole('button', { name: /Проверить/ })
    expect(verifyButtons).toHaveLength(2)
    fireEvent.click(verifyButtons[0])

    await waitFor(() => expect(api.verifyNodeSyncGroup).toHaveBeenCalledWith(5))
    await waitFor(() => {
      expect(
        screen
          .getAllByRole('button', { name: /Проверить/ })
          .every((button) => button.hasAttribute('disabled')),
      ).toBe(true)
    })

    fireEvent.click(screen.getAllByRole('button', { name: /Проверить/ })[1])
    expect(api.verifyNodeSyncGroup).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolveVerify({
        ready: true,
        shared_domain: 'ovpn.example.com',
        primary_node_id: 11,
        replicas: [],
        summary: 'ok',
      })
    })
    await waitFor(() => expect(notif.success).toHaveBeenCalled())
  })
})

describe('NodeSyncGroupSection: legacy-группа с одним доменом', () => {
  const legacyGroup: NodeSyncGroup = {
    ...createdGroup(),
    id: 8,
    shared_domain: 'old.example.com',
    shared_domain_wireguard: null,
    primary_node_id: 10,
    replica_node_ids: [11],
    replica_node_names: ['replica-11'],
  }

  it('не подставляет OpenVPN-домен в поле WireGuard и не материализует override при сохранении', async () => {
    api.updateNodeSyncGroup.mockReset()
    api.updateNodeSyncGroup.mockResolvedValue(legacyGroup)
    api.applyNodeSyncGroupSharedDomain.mockReset()
    render(<NodeSyncGroupSection nodes={nodes} groupsLoaded initialGroups={[legacyGroup]} />)

    fireEvent.click(screen.getByRole('button', { name: 'Изменить' }))
    const wireguardInput = screen.getByLabelText('Домен WG/AWG 1.5') as HTMLInputElement
    expect(wireguardInput.value).toBe('')

    fireEvent.change(screen.getByLabelText('Название группы'), { target: { value: 'EU-HA 2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() => expect(api.updateNodeSyncGroup).toHaveBeenCalledTimes(1))
    expect(api.updateNodeSyncGroup).toHaveBeenCalledWith(
      8,
      expect.objectContaining({
        name: 'EU-HA 2',
        shared_domain: 'old.example.com',
        shared_domain_wireguard: '',
      }),
    )
    await waitFor(() => expect(api.getNodeSyncGroups).toHaveBeenCalled())
    expect(api.applyNodeSyncGroupSharedDomain).not.toHaveBeenCalled()
  })
})

describe('NodeSyncGroupSection: опрос групп без лишних обновлений', () => {
  it('не вызывает onGroupsChanged, если опрос вернул те же группы', async () => {
    const group = createdGroup()
    const onGroupsChanged = vi.fn()
    api.getNodeSyncGroups.mockReset()
    api.getNodeSyncGroups.mockResolvedValue([group])
    render(
      <NodeSyncGroupSection
        nodes={nodes}
        groupsLoaded
        initialGroups={[group]}
        onGroupsChanged={onGroupsChanged}
      />,
    )

    const poll = interval.mock.mock.calls[interval.mock.mock.calls.length - 1][0] as () => void
    await act(async () => {
      poll()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(api.getNodeSyncGroups).toHaveBeenCalledTimes(1)
    expect(onGroupsChanged).not.toHaveBeenCalled()

    api.getNodeSyncGroups.mockResolvedValue([{ ...group, sync_status: 'synced' }])
    await act(async () => {
      poll()
      await Promise.resolve()
      await Promise.resolve()
    })

    await waitFor(() => expect(onGroupsChanged).toHaveBeenCalledTimes(1))
    expect(onGroupsChanged).toHaveBeenCalledWith([
      expect.objectContaining({ sync_status: 'synced' }),
    ])
  })
})

describe('NodeSyncGroupSection: ошибка загрузки групп из контекста', () => {
  it('показывает ошибку с повтором вместо пустого состояния', async () => {
    const onRetryGroups = vi.fn(async () => undefined)
    render(
      <NodeSyncGroupSection
        nodes={nodes}
        groupsLoaded={false}
        initialGroups={[]}
        groupsError="Сервис недоступен"
        onRetryGroups={onRetryGroups}
      />,
    )

    expect(await screen.findByText('Сервис недоступен')).toBeTruthy()
    expect(screen.queryByText(/Нет групп/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Повторить/ }))
    expect(onRetryGroups).toHaveBeenCalledTimes(1)
  })
})

describe('NodeSyncGroupSection: offline-участники в редактировании', () => {
  const mixedNodes = [
    node(10, 'primary-10'),
    node(11, 'replica-11', 'offline'),
    node(12, 'replica-12'),
  ]
  const group: NodeSyncGroup = {
    ...createdGroup(),
    id: 7,
    primary_node_id: 10,
    replica_node_ids: [11, 12],
    replica_node_names: ['replica-11', 'replica-12'],
  }

  it('показывает offline-реплику с пометкой и позволяет снять её', async () => {
    api.updateNodeSyncGroup.mockReset()
    api.updateNodeSyncGroup.mockResolvedValue({ ...group, replica_node_ids: [12] })
    render(<NodeSyncGroupSection nodes={mixedNodes} groupsLoaded initialGroups={[group]} />)

    fireEvent.click(screen.getByRole('button', { name: 'Изменить' }))
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    const offlineReplica = await screen.findByRole('button', {
      name: /replica-11.*Не в сети/i,
    })
    fireEvent.click(offlineReplica)
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(api.updateNodeSyncGroup).toHaveBeenCalledWith(
        7,
        expect.objectContaining({ primary_node_id: 10, replica_node_ids: [12] }),
      ),
    )
  })

  it('показывает offline-primary выбранным и с пометкой', () => {
    const offlinePrimaryGroup: NodeSyncGroup = {
      ...group,
      primary_node_id: 10,
      replica_node_ids: [11],
      replica_node_names: ['replica-11'],
    }
    const offlineNodes = [
      node(10, 'primary-10', 'offline'),
      node(11, 'replica-11'),
    ]
    render(
      <NodeSyncGroupSection
        nodes={offlineNodes}
        groupsLoaded
        initialGroups={[offlinePrimaryGroup]}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Изменить' }))
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    const select = primarySelect()
    const option = Array.from(select.options).find((item) => item.value === '10')

    expect(select.value).toBe('10')
    expect(option?.textContent).toContain('Не в сети')
  })
})

describe('NodeSyncGroupSection: первая синхронизация новой группы', () => {
  it('создание с настройкой сначала спрашивает про замену реплики', async () => {
    renderSection()
    fireEvent.click(screen.getByRole('button', { name: /Создать группу/ }))
    fireEvent.change(screen.getByLabelText('Название группы'), { target: { value: 'EU-HA' } })
    fireEvent.change(screen.getByLabelText('Домен OpenVPN'), { target: { value: 'ovpn.example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'replica-12' }))
    fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
    fireEvent.click(screen.getByRole('button', { name: 'Создать' }))

    const confirm = await screen.findByRole('button', { name: 'Синхронизировать' })
    expect(api.createNodeSyncGroup).toHaveBeenCalled()
    expect(api.setupNodeSyncGroup).not.toHaveBeenCalled()
    fireEvent.click(confirm)
    await waitFor(() => expect(api.setupNodeSyncGroup).toHaveBeenCalledWith(5))
  })
})
