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
  previewBulkNodes: vi.fn<() => Promise<unknown>>(),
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
