// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import NodeBulkActionsBar from './NodeBulkActionsBar'
import type { Node } from '@/types'

const visibleOfflineNodes = [
  {
    id: 1,
    name: 'offline-1',
    host: '10.0.0.1',
    status: 'offline',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    mtls_enabled: false,
    metadata: {},
  },
  {
    id: 2,
    name: 'offline-2',
    host: '10.0.0.2',
    status: 'offline',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    mtls_enabled: false,
    metadata: {},
  },
] as unknown as Node[]

const noop = () => {}

function renderBar(nodes: Node[], selectedNodeIds: number[]) {
  return render(
    <NodeBulkActionsBar
      nodes={nodes}
      selectedNodeIds={selectedNodeIds}
      bulkBusy={false}
      rollingUpdating={false}
      rollPolling={false}
      onSelectAll={noop}
      onClearSelection={noop}
      onBulkHealth={noop}
      onBulkRollingUpdate={noop}
      onBulkEnableMtls={noop}
      onBulkDelete={noop}
    />,
  )
}

afterEach(cleanup)

describe('NodeBulkActionsBar: выбор только в видимом срезе', () => {
  it('считает в «Выбрано» только видимые узлы, даже если скрыты другие', () => {
    renderBar(visibleOfflineNodes, [1, 2, 3, 4, 5])

    expect(screen.getByText('Выбрано: 2 из 2')).toBeTruthy()
    expect(screen.queryByText('Выбрано: 5 из 2')).toBeNull()
    expect(screen.getByRole('button', { name: 'Выбрать все' }).hasAttribute('disabled')).toBe(true)
    expect(screen.getByRole('button', { name: 'Удалить (2)' }).hasAttribute('disabled')).toBe(false)
    expect(
      screen.getByRole('button', { name: 'Включить mTLS (2)' }).hasAttribute('disabled'),
    ).toBe(false)
  })

  it('не запускает обновление агентов для локального и прокси-узлов', () => {
    const ineligible = [
      { ...visibleOfflineNodes[0], id: 10, name: 'local', is_local: true },
      { ...visibleOfflineNodes[1], id: 11, name: 'proxy', node_kind: 'proxy' },
    ] as unknown as Node[]

    renderBar(ineligible, [10, 11])

    expect(screen.getByRole('button', { name: 'Обновить агентов по очереди' }).hasAttribute('disabled')).toBe(
      true,
    )
  })

  it('не активирует действия, если выбраны только скрытые узлы', () => {
    renderBar(visibleOfflineNodes, [3, 4, 5])

    expect(screen.getByText('Выбрано: 0 из 2')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Проверить здоровье' }).hasAttribute('disabled')).toBe(
      true,
    )
    expect(screen.getByRole('button', { name: 'Обновить агентов по очереди' }).hasAttribute('disabled')).toBe(
      true,
    )
    expect(screen.getByRole('button', { name: 'Удалить' }).hasAttribute('disabled')).toBe(true)
  })
})
