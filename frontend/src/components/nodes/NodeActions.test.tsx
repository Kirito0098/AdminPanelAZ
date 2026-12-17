// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import NodeActions from './NodeActions'
import type { Node } from '@/types'

const localNode = {
  id: 1,
  name: 'local',
  host: '127.0.0.1',
  status: 'online',
  node_kind: 'vpn',
  is_local: true,
  transport: 'http',
  mtls_enabled: false,
  metadata: {},
} as unknown as Node

const remoteNode = {
  ...localNode,
  id: 2,
  name: 'remote',
  host: '10.0.0.2',
  is_local: false,
} as unknown as Node

const noop = () => {}

function renderActions(compact = false, node: Node = localNode, isReplica = false) {
  return render(
    <NodeActions
      node={node}
      isActive={false}
      isReplica={isReplica}
      isProxy={false}
      healthLoading={false}
      activateLoading={false}
      onActivate={noop}
      onHealth={noop}
      onUpdate={noop}
      onRestart={noop}
      onRotateKey={noop}
      onTransportChange={noop}
      onEdit={noop}
      onDelete={noop}
      compact={compact}
    />,
  )
}

afterEach(cleanup)

describe('NodeActions: имя действия проверки узла', () => {
  it('называется «Здоровье» — как в документации, а не «Проверить связь»', () => {
    renderActions()
    const button = screen.getByRole('button', { name: 'Здоровье' })
    expect(button.getAttribute('title')).toBe('Здоровье')
    expect(screen.queryByTitle('Проверить связь')).toBeNull()
  })

  it('в компактном виде у иконки есть доступное имя', () => {
    renderActions(true)
    expect(screen.getByRole('button', { name: 'Здоровье' })).toBeTruthy()
  })
})

describe('NodeActions: локальный узел', () => {
  it('скрывает «Обновить» и «Перезапуск»', () => {
    renderActions()
    expect(screen.queryByTitle('Обновление узла')).toBeNull()
    expect(screen.queryByTitle('Перезапуск node agent')).toBeNull()
  })

  it('показывает «Обновить» и «Перезапуск» для удалённого узла', () => {
    renderActions(false, remoteNode)
    expect(screen.getByRole('button', { name: 'Обновить' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Перезапуск' })).toBeTruthy()
  })
})

describe('NodeActions: SSH-узел', () => {
  it('передаёт действие «Настроить SSH» для SSH-узла', () => {
    const onConfigureSsh = vi.fn()
    const sshNode = { ...remoteNode, transport: 'ssh' } as Node
    render(
      <NodeActions
        node={sshNode}
        isActive={false}
        isReplica={false}
        isProxy={false}
        healthLoading={false}
        activateLoading={false}
        onActivate={noop}
        onHealth={noop}
        onUpdate={noop}
        onRestart={noop}
        onRotateKey={noop}
        onTransportChange={noop}
        onConfigureSsh={onConfigureSsh}
        onEdit={noop}
        onDelete={noop}
      />,
    )

    fireEvent.click(screen.getByTitle('Настроить SSH'))
    expect(onConfigureSsh).toHaveBeenCalledTimes(1)
  })
})

describe('NodeActions: HA-реплика', () => {
  it('не предлагает активировать реплику', () => {
    renderActions(false, remoteNode, true)
    expect(screen.queryByRole('button', { name: 'Активировать' })).toBeNull()
  })

  it('предлагает активировать обычный удалённый узел', () => {
    renderActions(false, remoteNode, false)
    expect(screen.getByRole('button', { name: 'Активировать' })).toBeTruthy()
  })
})
