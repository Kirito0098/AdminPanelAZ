// @vitest-environment jsdom
import { useState } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import MiniConfirmDialog from '@/tg-mini/components/MiniConfirmDialog'

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

const baseProps = {
  open: true,
  title: 'Удалить клиента?',
  description: 'Аккаунт и все его конфиги будут удалены без возможности восстановления.',
  confirmLabel: 'Удалить',
  onCancel: () => {},
}

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function Harness({ onConfirm }: { onConfirm: () => void | Promise<void> }) {
  const [open, setOpen] = useState(true)
  return (
    <MiniConfirmDialog
      {...baseProps}
      open={open}
      onConfirm={async () => {
        await onConfirm()
        setOpen(false)
      }}
      onCancel={() => setOpen(false)}
    />
  )
}

afterEach(() => {
  cleanup()
})

describe('MiniConfirmDialog default focus', () => {
  it('focuses the safe «Отмена» action, not the destructive confirm', async () => {
    render(<MiniConfirmDialog {...baseProps} onConfirm={() => {}} />)

    await waitFor(() =>
      expect((document.activeElement as HTMLElement | null)?.textContent).toContain('Отмена'),
    )
    expect(screen.getByRole('button', { name: 'Удалить' })).not.toBe(document.activeElement)
  })
})

describe('MiniConfirmDialog busy state', () => {
  it('stays open with a busy confirm button until the action resolves', async () => {
    const gate = deferred()
    render(<Harness onConfirm={() => gate.promise} />)

    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    expect(screen.getByText('Удалить клиента?')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Удалить' }) as HTMLButtonElement).disabled).toBe(true)
    expect(document.querySelector('.animate-spin')).not.toBeNull()

    await act(async () => gate.resolve())

    await waitFor(() => expect(screen.queryByText('Удалить клиента?')).toBeNull())
  })

  it('stays open when the confirm action rejects', async () => {
    const gate = deferred()
    render(
      <MiniConfirmDialog
        {...baseProps}
        onConfirm={() =>
          gate.promise.then(() => {
            throw new Error('network')
          })
        }
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    await act(async () => gate.resolve())

    expect(screen.getByText('Удалить клиента?')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Удалить' }) as HTMLButtonElement).disabled).toBe(false)
  })
})
