// @vitest-environment jsdom
import { StrictMode, useState } from 'react'
import type { WarperDomainsResponse } from '@/types'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getWarperDomains: vi.fn(async () => ({ user_text: 'a.com\n', domains: [], lists: { gemini: false, chatgpt: false } })),
  setWarperDomainList: vi.fn(async () => ({})),
  postWarperUpdateLists: vi.fn(async () => ({ message: 'ok' })),
  saveWarperUserDomainsText: vi.fn(async () => ({ message: 'Домены сохранены' })),
}))

const node = vi.hoisted(() => ({ active: { id: 1, name: 'node-a' } as { id: number; name: string } }))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: node.active }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

import DomainsTab from '@/components/warper/DomainsTab'

const HEALTH = { installed: true } as never

function RemountHost() {
  const [payload, setPayload] = useState<WarperDomainsResponse>({
    user_text: 'a.com\n',
    domains: [],
    lists: { gemini: false, chatgpt: false },
  })
  const [mounted, setMounted] = useState(true)
  return (
    <>
      <button type="button" onClick={() => setMounted((value) => !value)}>
        toggle
      </button>
      {mounted && (
        <DomainsTab health={HEALTH} initialDomains={payload} onDomainsPayload={setPayload} />
      )}
    </>
  )
}

function textarea(container: HTMLElement): HTMLTextAreaElement {
  const el = container.querySelector('textarea')
  if (!el) throw new Error('textarea not found')
  return el
}

beforeEach(() => {
  node.active = { id: 1, name: 'node-a' }
  for (const fn of Object.values(api)) fn.mockClear()
  api.getWarperDomains.mockResolvedValue({ user_text: 'a.com\n', domains: [], lists: { gemini: false, chatgpt: false } })
  api.saveWarperUserDomainsText.mockResolvedValue({ message: 'Домены сохранены' })
})

afterEach(() => {
  cleanup()
})

describe('DomainsTab черновик пользовательских доменов', () => {
  it('повторный запуск эффектов не теряет уже загруженный список узла', async () => {
    const { container } = render(
      <StrictMode>
        <DomainsTab health={HEALTH} initialDomains={{ user_text: 'node.example', domains: [] }} />
      </StrictMode>,
    )
    await waitFor(() => expect(textarea(container).value).toBe('node.example'))
    expect(api.getWarperDomains).not.toHaveBeenCalled()
  })

  it('не отправляет повторное переключение списка, пока не завершилось первое', async () => {
    let finish!: () => void
    api.setWarperDomainList.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({})
    }))
    render(<DomainsTab health={HEALTH} initialDomains={{ user_text: 'node.example', domains: [] }} />)
    const toggle = screen.getAllByRole('switch')[0]
    fireEvent.click(toggle)
    fireEvent.click(toggle)
    expect(api.setWarperDomainList).toHaveBeenCalledTimes(1)
    finish()
    await waitFor(() => expect(api.getWarperDomains).toHaveBeenCalled())
  })

  it('переключатель встроенного списка не затирает несохранённый текст', async () => {
    const { container } = render(
      <DomainsTab health={HEALTH} initialDomains={{ user_text: 'a.com\n', domains: [], lists: { gemini: false, chatgpt: false } }} />,
    )
    const field = textarea(container)
    await waitFor(() => expect(field.value).toBe('a.com'))

    fireEvent.change(field, { target: { value: 'b.com\n' } })
    expect(screen.getByText('Есть несохранённые изменения')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Google Gemini: выключен'))

    await waitFor(() => expect(api.setWarperDomainList).toHaveBeenCalledWith('gemini', true))
    await waitFor(() => expect(api.getWarperDomains).toHaveBeenCalled())
    await waitFor(() => expect(textarea(container).value).toBe('b.com\n'))
    expect(screen.getByText('Есть несохранённые изменения')).toBeTruthy()
  })

  it('после сохранения свежий payload применяется и бейдж гаснет', async () => {
    const { container } = render(
      <DomainsTab health={HEALTH} initialDomains={{ user_text: 'a.com\n', domains: [], lists: { gemini: false, chatgpt: false } }} />,
    )
    const field = textarea(container)
    await waitFor(() => expect(field.value).toBe('a.com'))

    fireEvent.change(field, { target: { value: 'b.com\n' } })
    fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))

    await waitFor(() => expect(api.saveWarperUserDomainsText).toHaveBeenCalledWith('b.com\n'))
    await waitFor(() => expect(screen.queryByText('Есть несохранённые изменения')).toBeNull())
    expect(textarea(container).value).toBe('b.com\n')
  })

  it('обновление списков из репозитория не затирает несохранённый текст', async () => {
    const { container } = render(
      <DomainsTab health={HEALTH} initialDomains={{ user_text: 'a.com\n', domains: [], lists: { gemini: false, chatgpt: false } }} />,
    )
    const field = textarea(container)
    await waitFor(() => expect(field.value).toBe('a.com'))

    fireEvent.change(field, { target: { value: 'c.com\n' } })
    fireEvent.click(screen.getByRole('button', { name: /Обновить списки из репозитория/ }))

    await waitFor(() => expect(api.postWarperUpdateLists).toHaveBeenCalled())
    await waitFor(() => expect(api.getWarperDomains).toHaveBeenCalled())
    await waitFor(() => expect(textarea(container).value).toBe('c.com\n'))
  })

  it('возврат на вкладку после сохранения показывает сохранённый текст, а не старый сид', async () => {
    const { container } = render(<RemountHost />)
    const field = textarea(container)
    await waitFor(() => expect(field.value).toBe('a.com'))

    fireEvent.change(field, { target: { value: 'b.com\n' } })
    fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))
    await waitFor(() => expect(screen.queryByText('Есть несохранённые изменения')).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: 'toggle' }))
    fireEvent.click(screen.getByRole('button', { name: 'toggle' }))

    await waitFor(() => expect(textarea(container).value).toBe('b.com'))
    expect(screen.queryByText('Есть несохранённые изменения')).toBeNull()
  })
})
