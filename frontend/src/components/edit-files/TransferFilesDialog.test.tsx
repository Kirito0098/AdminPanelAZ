// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TransferFilesDialog from './TransferFilesDialog'
import type { EditFileEntry, Node } from '@/types'

vi.mock('@/components/shared/AppDialog', () => ({
  default: ({
    open,
    children,
    footer,
  }: {
    open: boolean
    children: React.ReactNode
    footer?: React.ReactNode
  }) => (open ? <div>{children}{footer}</div> : null),
}))

vi.mock('@/components/ui/switch', () => ({
  Switch: ({
    id,
    checked,
    onCheckedChange,
  }: {
    id?: string
    checked: boolean
    onCheckedChange: (checked: boolean) => void
  }) => (
    <input
      id={id}
      type="checkbox"
      checked={checked}
      onChange={(event) => onCheckedChange(event.target.checked)}
    />
  ),
}))

function node(id: number, name: string): Node {
  return {
    id,
    name,
    host: `10.0.0.${id}`,
    status: 'online',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

const files: EditFileEntry[] = [
  { key: 'custom.lua', filename: 'custom.lua', title: 'custom.lua' },
  { key: 'setup', filename: 'setup', title: 'setup' },
] as unknown as EditFileEntry[]

function transferResult() {
  return {
    success: true,
    message: 'ok',
    source_node_id: 1,
    source_node_name: 'source-1',
    files: ['custom.lua'],
    file_keys: ['custom.lua'],
    run_doall: false,
    nodes_success: 1,
    nodes_failed: 0,
    nodes_skipped: 0,
    total_transferred: 1,
    per_node: [],
  }
}

type TransferOptions = {
  fileKeys: string[]
  targetNodeIds: number[] | null
  allOnline: boolean
  runDoall: boolean
  contentOverrides: Record<string, string> | null
}

const baseProps = {
  open: true,
  onOpenChange: vi.fn(),
  sourceNode: node(1, 'source-1'),
  files,
  activeFileKey: 'custom.lua',
  editorContent: 'EDITOR-CONTENT',
  hasUnsavedChanges: false,
  loading: false,
}

afterEach(cleanup)

describe('TransferFilesDialog: обновление списка узлов не сбрасывает выбор', () => {
  it('режим «только открытый файл» и выбранный узел переживают новый массив nodes', async () => {
    const onTransfer = vi.fn(async (_options: TransferOptions) => transferResult())
    const view = render(
      <TransferFilesDialog {...baseProps} nodes={[node(1, 'source-1'), node(2, 'target-2')]} onTransfer={onTransfer} />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Только открытый файл/ }))
    const targetBox = screen.getByText('target-2').closest('label')?.querySelector('input') as HTMLInputElement
    fireEvent.change(targetBox, { target: { checked: true } })

    // NodeContext обновляет список каждые 45 с: новый массив того же состава.
    view.rerender(
      <TransferFilesDialog
        {...baseProps}
        nodes={[node(1, 'source-1'), node(2, 'target-2')]}
        onTransfer={onTransfer}
      />,
    )

    expect((screen.getByRole('button', { name: /Только открытый файл/ }) as HTMLElement).className).toContain(
      'border-primary/50',
    )
    fireEvent.click(screen.getByRole('button', { name: /Перенести/ }))

    await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
    expect(onTransfer.mock.calls[0][0]).toMatchObject({
      fileKeys: ['custom.lua'],
      targetNodeIds: [2],
      allOnline: false,
      contentOverrides: null,
    })
  })

  it('в режиме «все файлы» несохранённый буфер не уходит в перенос', async () => {
    const onTransfer = vi.fn(async (_options: TransferOptions) => transferResult())
    render(
      <TransferFilesDialog
        {...baseProps}
        nodes={[node(1, 'source-1'), node(2, 'target-2')]}
        hasUnsavedChanges
        onTransfer={onTransfer}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Только открытый файл/ }))
    fireEvent.click(screen.getByLabelText('Несохранённые правки'))
    const targetInput = screen.getByText('target-2').closest('label')?.querySelector('input') as HTMLInputElement
    fireEvent.change(targetInput, { target: { checked: true } })

    fireEvent.click(screen.getByRole('button', { name: /Все файлы/ }))
    const transferBtn = screen.getByRole('button', { name: /Перенести/ }) as HTMLButtonElement
    fireEvent.click(transferBtn)

    await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
    expect(onTransfer.mock.calls[0][0]).toMatchObject({
      allOnline: false,
      contentOverrides: null,
    })
  })

  it('в режиме «только открытый файл» несохранённый буфер уходит в перенос', async () => {
    const onTransfer = vi.fn(async (_options: TransferOptions) => transferResult())
    render(
      <TransferFilesDialog
        {...baseProps}
        nodes={[node(1, 'source-1'), node(2, 'target-2')]}
        hasUnsavedChanges
        onTransfer={onTransfer}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Только открытый файл/ }))
    fireEvent.click(screen.getByLabelText('Несохранённые правки'))
    const targetInput = screen.getByText('target-2').closest('label')?.querySelector('input') as HTMLInputElement
    fireEvent.change(targetInput, { target: { checked: true } })

    fireEvent.click(screen.getByRole('button', { name: /Перенести/ }))

    await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
    expect(onTransfer.mock.calls[0][0]).toMatchObject({
      fileKeys: ['custom.lua'],
      contentOverrides: { 'custom.lua': 'EDITOR-CONTENT' },
    })
  })
})
