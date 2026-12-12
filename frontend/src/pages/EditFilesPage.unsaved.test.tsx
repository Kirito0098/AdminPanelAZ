// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getEditFiles: vi.fn(),
  getEditFileContent: vi.fn(),
  saveEditFile: vi.fn(async () => ({ message: 'ok' })),
  saveEditFilesBatch: vi.fn(async () => ({ message: 'ok' })),
}))

const node = vi.hoisted(() => ({
  active: { id: 1, name: 'node-a', status: 'online' },
  nodes: [] as unknown[],
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNode: node.active,
    activeNodeHa: null,
    nodes: node.nodes,
    loading: false,
  }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({
    startGlobal: vi.fn(),
    doneGlobal: vi.fn(),
    withInline: <T,>(fn: () => Promise<T>) => fn(),
    trackBackgroundTask: vi.fn(),
  }),
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

import EditFilesPage from '@/pages/EditFilesPage'

const FILES = [{ key: 'include_ips', title: 'Включить IP/CIDR', filename: 'include-ips.txt' }]

beforeEach(() => {
  node.active = { id: 1, name: 'node-a', status: 'online' }
  for (const fn of Object.values(api)) fn.mockClear()
  api.getEditFiles.mockResolvedValue(FILES)
  api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: '10.0.0.0/8\n' })
})

afterEach(() => {
  cleanup()
})

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/edit-files']}>
      <EditFilesPage />
    </MemoryRouter>,
  )
}

function editor(container: HTMLElement): HTMLTextAreaElement {
  const el = container.querySelector('textarea')
  if (!el) throw new Error('editor not found')
  return el
}

describe('EditFilesPage черновик при смене узла', () => {
  it('не стирает несохранённые правки при переключении узла', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))

    fireEvent.change(editor(container), { target: { value: '10.0.0.0/8\n192.168.0.0/16\n' } })
    expect(screen.getByText('изменено')).toBeTruthy()

    node.active = { id: 2, name: 'node-b', status: 'online' }
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())
    expect(editor(container).value).toBe('10.0.0.0/8\n192.168.0.0/16\n')
    expect(api.getEditFileContent).toHaveBeenCalledTimes(1)
  })

  it('позволяет явно загрузить файл нового узла', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    fireEvent.change(editor(container), { target: { value: 'edited\n' } })

    node.active = { id: 2, name: 'node-b', status: 'online' }
    api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: 'node-b\n' })
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: 'Загрузить с текущего узла' }))

    await waitFor(() => expect(editor(container).value).toBe('node-b\n'))
  })
})
