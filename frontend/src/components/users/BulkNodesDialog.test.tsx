// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BulkNodesDialog from './BulkNodesDialog'
import type { BulkNodesPreviewResponse } from '@/types'

const api = vi.hoisted(() => ({
  getNodes: vi.fn<() => Promise<unknown>>(async () => [
    { id: 1, name: 'srv-a', portal_label: 'srv-a', status: 'online', node_kind: 'vpn' },
    { id: 2, name: 'srv-b', portal_label: 'srv-b', status: 'online', node_kind: 'vpn' },
  ]),
  getNodeSyncGroups: vi.fn<() => Promise<unknown>>(async () => []),
}))

const usersApi = vi.hoisted(() => ({
  previewBulkNodes: vi.fn<(body: unknown) => Promise<unknown>>(),
  startBulkNodes: vi.fn<() => Promise<unknown>>(),
}))

vi.mock('@/api/nodes', () => api)
vi.mock('@/api/users', () => usersApi)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

function preview(count: number): BulkNodesPreviewResponse {
  return {
    affected: Array.from({ length: count }, (_, i) => ({ user_id: i, username: `u${i}` })),
    skipped: {},
    without_telegram: [],
    configs_to_create: 1,
    configs_to_delete: 1,
    notify_text_preview: null,
  } as unknown as BulkNodesPreviewResponse
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function renderDialog() {
  return render(
    <BulkNodesDialog
      open
      onOpenChange={() => {}}
      presetNodeId={1}
      presetAction="add"
      selectedUserIds={[5]}
      listFilter={{}}
      onStarted={() => {}}
    />,
  )
}

beforeEach(() => {
  usersApi.previewBulkNodes.mockReset()
})

afterEach(cleanup)

describe('BulkNodesDialog предпросмотр массовой операции', () => {
  it('ответ устаревшего предпросмотра не появляется после смены действия', async () => {
    const stale = deferred<BulkNodesPreviewResponse>()
    usersApi.previewBulkNodes.mockReturnValue(stale.promise)

    renderDialog()
    const previewButton = await screen.findByRole('button', { name: /Предпросмотр/ })
    fireEvent.click(previewButton)
    await waitFor(() => expect(usersApi.previewBulkNodes).toHaveBeenCalledTimes(1))

    // Пользователь меняет действие, пока запрос в полёте — превью обнулено.
    fireEvent.click(screen.getByText('Убрать сервер'))

    await act(async () => {
      stale.resolve(preview(3))
    })

    expect(screen.queryByText(/Затронуто пользователей/)).toBeNull()
    const again = await screen.findByRole('button', { name: /Предпросмотр/ })
    expect(again.textContent).toContain('Предпросмотр')
  })
})

describe('BulkNodesDialog: область по умолчанию', () => {
  it('выбирает отмеченных абонентов, а не «Все с набором»', async () => {
    usersApi.previewBulkNodes.mockResolvedValue(preview(1))
    render(
      <BulkNodesDialog
        open
        onOpenChange={() => {}}
        selectedUserIds={[5, 6]}
        listFilter={{ state: 'all', active: false }}
        onStarted={() => {}}
      />,
    )

    const selected = screen.getByRole('radio', { name: /Выбранные \(2\)/ }) as HTMLInputElement
    expect(selected.checked).toBe(true)
    await waitFor(() =>
      expect((screen.getByLabelText('Сервер') as HTMLSelectElement).options.length).toBeGreaterThan(1),
    )
    fireEvent.change(screen.getByLabelText('Сервер'), { target: { value: '1' } })

    fireEvent.click(await screen.findByRole('button', { name: /Предпросмотр/ }))
    await waitFor(() => expect(usersApi.previewBulkNodes).toHaveBeenCalledTimes(1))
    expect(usersApi.previewBulkNodes.mock.calls[0][0]).toMatchObject({
      scope: { mode: 'user_ids', user_ids: [5, 6] },
    })
  })

  it('при активном фильтре берёт именно видимый список фильтра', async () => {
    usersApi.previewBulkNodes.mockResolvedValue(preview(1))
    render(
      <BulkNodesDialog
        open
        onOpenChange={() => {}}
        selectedUserIds={[]}
        listFilter={{ state: 'attention', q: '777', active: true, userIds: [7, 9] }}
        onStarted={() => {}}
      />,
    )

    const filterRadio = screen.getByRole('radio', { name: /Текущий фильтр/ }) as HTMLInputElement
    expect(filterRadio.checked).toBe(true)
    await waitFor(() =>
      expect((screen.getByLabelText('Сервер') as HTMLSelectElement).options.length).toBeGreaterThan(1),
    )
    fireEvent.change(screen.getByLabelText('Сервер'), { target: { value: '1' } })

    fireEvent.click(await screen.findByRole('button', { name: /Предпросмотр/ }))
    await waitFor(() => expect(usersApi.previewBulkNodes).toHaveBeenCalledTimes(1))
    expect(usersApi.previewBulkNodes.mock.calls[0][0]).toMatchObject({
      scope: { mode: 'user_ids', user_ids: [7, 9] },
    })
  })

  it('пресет с карточки сервера по-прежнему открывается на «Все с набором»', async () => {
    render(
      <BulkNodesDialog
        open
        onOpenChange={() => {}}
        presetNodeId={1}
        presetAction="add"
        selectedUserIds={[5]}
        listFilter={{ state: 'attention', active: true, userIds: [5] }}
        onStarted={() => {}}
      />,
    )

    const all = screen.getByRole('radio', { name: /Все с набором/ }) as HTMLInputElement
    expect(all.checked).toBe(true)
  })
})
