// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RouteResultsPanel from './RouteResultsPanel'

type RoutingResultContent = { key: string; filename: string; content: string; line_count: number }

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getRoutingResults: vi.fn<() => Promise<unknown>>(async () => ({
    files: [
      { key: 'keenetic_wg', filename: 'keenetic.wg', exists: true, line_count: 5 },
      { key: 'mikrotik_wg', filename: 'mikrotik.rsc', exists: true, line_count: 7 },
    ],
  })),
  getRoutingResultContent: vi.fn<() => Promise<unknown>>(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}))

const nodeCtx = vi.hoisted(() => ({
  activeNode: { id: 1, name: 'main' },
  defaultNodeId: 1,
  nodes: [{ id: 1, name: 'main' }],
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => nodeCtx }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

function result(key: string, content: string): RoutingResultContent {
  return {
    key,
    filename: key === 'keenetic_wg' ? 'keenetic.wg' : 'mikrotik.rsc',
    content,
    line_count: 3,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (err: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function previewButton(label: string) {
  const row = screen.getByText(label).closest('li')
  if (!row) throw new Error(`row ${label} not found`)
  const btn = Array.from(row.querySelectorAll('button')).find((b) =>
    b.textContent?.includes('Просмотр'),
  )
  if (!btn) throw new Error(`preview button in ${label} not found`)
  return btn
}

beforeEach(() => {
  api.getRoutingResultContent.mockReset()
})

afterEach(cleanup)

it('после отказа узла повторно запрашивает файлы и снимает ошибку', async () => {
  api.getRoutingResults.mockRejectedValueOnce(new api.ApiError('node_offline'))
  render(<RouteResultsPanel />)
  expect((await screen.findByRole('alert')).textContent).toContain('node_offline')
  expect(screen.queryByRole('list')).toBeNull()
  fireEvent.click(screen.getByRole('button'))
  await screen.findByText('Keenetic')
  expect(screen.queryByRole('alert')).toBeNull()
})

describe('RouteResultsPanel предпросмотр файлов', () => {
  it('задержанный ответ первого роутера не перекрывает второй', async () => {
    const keenetic = deferred<RoutingResultContent>()
    const mikrotik = deferred<RoutingResultContent>()
    api.getRoutingResultContent
      .mockReturnValueOnce(keenetic.promise)
      .mockReturnValueOnce(mikrotik.promise)

    render(<RouteResultsPanel />)
    await screen.findByText('Keenetic')

    fireEvent.click(previewButton('Keenetic'))
    fireEvent.click(previewButton('MikroTik'))
    await waitFor(() => expect(api.getRoutingResultContent).toHaveBeenCalledTimes(2))

    await act(async () => {
      mikrotik.resolve(result('mikrotik_wg', 'MIKROTIK-CONTENT'))
    })
    // Ответ Keenetic догоняет, когда на экране уже MikroTik.
    await act(async () => {
      keenetic.resolve(result('keenetic_wg', 'KEENETIC-CONTENT'))
    })

    const box = screen.getByRole('textbox')
    expect((box as HTMLTextAreaElement).value).toBe('MIKROTIK-CONTENT')
    expect(screen.getAllByText('MikroTik').length).toBeGreaterThan(0)
    expect(screen.queryByText('KEENETIC-CONTENT')).toBeNull()
  })

  it('ошибка прежнего запроса не закрывает открытый диалог текущего', async () => {
    const keenetic = deferred<RoutingResultContent>()
    const mikrotik = deferred<RoutingResultContent>()
    api.getRoutingResultContent
      .mockReturnValueOnce(keenetic.promise)
      .mockReturnValueOnce(mikrotik.promise)

    render(<RouteResultsPanel />)
    await screen.findByText('Keenetic')

    fireEvent.click(previewButton('Keenetic'))
    fireEvent.click(previewButton('MikroTik'))
    await waitFor(() => expect(api.getRoutingResultContent).toHaveBeenCalledTimes(2))

    await act(async () => {
      keenetic.reject(new Error('gone'))
    })
    // Диалог MikroTik остаётся открытым и ждёт свой ответ.
    expect(screen.queryByText('Загрузка...')).toBeTruthy()

    await act(async () => {
      mikrotik.resolve(result('mikrotik_wg', 'MIKROTIK-CONTENT'))
    })
    const box = screen.getByRole('textbox')
    expect((box as HTMLTextAreaElement).value).toBe('MIKROTIK-CONTENT')
  })
})

describe('RouteResultsPanel: публичные ссылки', () => {
  afterEach(() => {
    nodeCtx.defaultNodeId = 1
  })

  it.each([
    [1, 0],
    [2, 1],
  ])('предупреждает, когда ссылки ведут на другой узел (основной %i)', async (defaultNodeId, notes) => {
    nodeCtx.defaultNodeId = defaultNodeId
    render(<RouteResultsPanel showPublicLinks />)
    await screen.findByText('Keenetic')
    expect(screen.queryAllByRole('note')).toHaveLength(notes)
  })
})
