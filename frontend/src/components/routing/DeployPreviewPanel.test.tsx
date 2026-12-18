// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import DeployPreviewPanel from './DeployPreviewPanel'
import type { CidrDeployPreview } from '@/types'

afterEach(cleanup)

function preview(): CidrDeployPreview {
  return {
    success: true,
    message: 'Готово к развёртыванию',
    has_changes: true,
    nodes_previewed: 2,
    nodes_skipped: 1,
    nodes_errored: 1,
    per_node: [
      {
        node_id: 1,
        node_name: 'node-ok',
        status: 'ok',
        total_controller_routes: 10,
        total_node_routes: 10,
        files: [],
      },
      {
        node_id: 2,
        node_name: 'node-offline',
        status: 'skipped',
        error: 'Узел offline',
        files: [],
      },
      {
        node_id: 3,
        node_name: 'node-broken',
        status: 'error',
        error: 'Нет доступа к root',
        files: [],
      },
    ],
  }
}

describe('DeployPreviewPanel: пропущенные и ошибочные узлы', () => {
  it('показывает узлы, которые не будут развёрнуты, и их причину', () => {
    render(<DeployPreviewPanel preview={preview()} />)

    expect(screen.getByText('node-offline')).toBeTruthy()
    expect(screen.getByText('Узел offline')).toBeTruthy()
    expect(screen.getByText('node-broken')).toBeTruthy()
    expect(screen.getByText('Нет доступа к root')).toBeTruthy()
    expect(screen.getByText(/пропущено: 1, с ошибкой: 1/)).toBeTruthy()
  })

  it('не показывает блок пропущенных, когда все узлы в порядке', () => {
    const onlyOk = preview()
    onlyOk.nodes_skipped = 0
    onlyOk.nodes_errored = 0
    onlyOk.per_node = onlyOk.per_node?.filter((node) => node.status === 'ok')

    render(<DeployPreviewPanel preview={onlyOk} />)

    expect(screen.queryByText(/пропущено:/)).toBeNull()
  })
})
