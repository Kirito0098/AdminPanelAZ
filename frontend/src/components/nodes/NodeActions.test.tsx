// @vitest-environment jsdom
import type { ComponentProps } from 'react'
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

function renderActions(
  compact = false,
  node: Node = localNode,
  over: Partial<ComponentProps<typeof NodeActions>> = {},
) {
  return render(
    <NodeActions
      node={node}
      isActive={false}
      isDefault={false}
      isReplica={false}
      isProxy={false}
      healthLoading={false}
      activateLoading={false}
      onActivate={noop}
      onMakeDefault={noop}
      onHealth={noop}
      onUpdate={noop}
      onRestart={noop}
      onRotateKey={noop}
      onTransportChange={noop}
      onEdit={noop}
      onDelete={noop}
      compact={compact}
      {...over}
    />,
  )
}

afterEach(cleanup)

describe('NodeActions: доступное имя проверки узла', () => {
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
    expect(screen.getByRole('button', { name: 'Обновить агент' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Перезапустить агент' })).toBeTruthy()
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
        isDefault={false}
        isReplica={false}
        isProxy={false}
        healthLoading={false}
        activateLoading={false}
        onActivate={noop}
        onMakeDefault={noop}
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

describe('NodeActions: выбор узла', () => {
  const open = () => screen.queryByRole('button', { name: 'Открыть' }) !== null
  const makeDefault = () => screen.queryByRole('button', { name: 'Сделать основным для пользователей' }) !== null

  it.each([
    ['обычный узел', {}, true, true],
    ['открытый в этой вкладке', { isActive: true }, false, true],
    ['основной', { isDefault: true }, true, false],
    ['HA-реплика', { isReplica: true }, false, false],
    ['прокси', { isProxy: true }, false, false],
  ])('%s', (_name, over, canOpen, canMakeDefault) => {
    for (const compact of [false, true]) {
      renderActions(compact, remoteNode, over)
      expect([open(), makeDefault()]).toEqual([canOpen, canMakeDefault])
      cleanup()
    }
  })
})
