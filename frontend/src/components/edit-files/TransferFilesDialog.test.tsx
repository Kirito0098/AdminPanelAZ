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

    fireEvent.click(screen.getByRole('button', { name: /Копировать ·/ }))

    await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
    expect(onTransfer.mock.calls[0][0]).toMatchObject({
      fileKeys: ['custom.lua'],
      targetNodeIds: [2],
      allOnline: false,
      contentOverrides: null,
    })
  })

  it.each([
    {
      mode: 'все файлы',
      allFilesButton: true,
      expected: { allOnline: false, contentOverrides: null },
    },
    {
      mode: 'только открытый файл',
      allFilesButton: false,
      expected: {
        fileKeys: ['custom.lua'],
        contentOverrides: { 'custom.lua': 'EDITOR-CONTENT' },
      },
    },
  ])('$mode: несохранённый буфер учитывается по правилам режима', async ({ allFilesButton, expected }) => {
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

    if (allFilesButton) {
      fireEvent.click(screen.getByRole('button', { name: /Все файлы/ }))
    }
    fireEvent.click(screen.getByRole('button', { name: /Копировать ·/ }))

    await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
    expect(onTransfer.mock.calls[0][0]).toMatchObject(expected)
  })
})

it('после частичного отказа предлагает повтор только для неуспешной цели без автоприменения', async () => {
  const onTransfer = vi.fn(async (_options: TransferOptions) => ({
    ...transferResult(), success: false, nodes_failed: 1,
    per_node: [
      { node_id: 2, node_name: 'vpn2', status: 'success' as const, transferred_files: ['custom.lua'] },
      { node_id: 3, node_name: 'vpn3', status: 'failed' as const, transferred_files: [], error: 'offline' },
    ],
  }))
  render(<TransferFilesDialog {...baseProps} nodes={[baseProps.sourceNode, node(2, 'vpn2'), node(3, 'vpn3')]} onTransfer={onTransfer} />)
  fireEvent.click(screen.getAllByRole('checkbox')[0])
  fireEvent.click(screen.getByRole('button', { name: /Копировать ·/ }))
  fireEvent.click(await screen.findByRole('button', { name: /Повторить/ }))
  expect(onTransfer).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button', { name: /Копировать ·/ }))
  expect(onTransfer.mock.calls[1][0]).toMatchObject({ targetNodeIds: [3], allOnline: false, runDoall: false })
})

it('при выборе всех узлов отправляет только доступные VPN-назначения и открытый файл', async () => {
  const onTransfer = vi.fn(async (_options: TransferOptions) => transferResult())
  const nodes: Node[] = [
    baseProps.sourceNode, node(2, 'vpn2'), node(3, 'vpn3'),
    { ...node(4, 'proxy4'), node_kind: 'proxy' },
    { ...node(5, 'vpn5'), status: 'offline' },
  ]
  render(<TransferFilesDialog {...baseProps} nodes={nodes} onTransfer={onTransfer} />)
  fireEvent.click(screen.getAllByRole('checkbox')[0])
  fireEvent.click(screen.getByRole('button', { name: /Копировать ·/ }))
  await waitFor(() => expect(onTransfer).toHaveBeenCalledTimes(1))
  expect(onTransfer.mock.calls[0][0]).toMatchObject({
    fileKeys: ['custom.lua'],
    targetNodeIds: [2, 3],
    allOnline: false,
  })
})
