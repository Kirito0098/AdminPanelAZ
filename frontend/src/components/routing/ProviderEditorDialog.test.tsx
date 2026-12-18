// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ProviderEditorDialog from './ProviderEditorDialog'
import type { RoutingProviderContent } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getRoutingProviderContent: vi.fn<() => Promise<unknown>>(),
  saveRoutingProviderContent: vi.fn<() => Promise<unknown>>(),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({
  useHaReplicaReadonly: () => false,
}))

function content(file: string, body: string): RoutingProviderContent {
  return { filename: file, content: body, cidr_count: 2 }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (err: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

type DialogProps = Parameters<typeof ProviderEditorDialog>[0]

function renderDialog(props: DialogProps) {
  return render(<ProviderEditorDialog {...props} />)
}

beforeEach(() => {
  api.getRoutingProviderContent.mockReset()
  api.saveRoutingProviderContent.mockReset()
  api.saveRoutingProviderContent.mockResolvedValue({ filename: 'x', cidr_count: 1 })
})

afterEach(() => {
  cleanup()
})

describe('ProviderEditorDialog смена файла во время загрузки', () => {
  it('задержанный ответ первого файла не попадает в редактор второго файла', async () => {
    const onOpenChange = vi.fn()
    const first = deferred<RoutingProviderContent>()
    const second = deferred<RoutingProviderContent>()
    api.getRoutingProviderContent
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)

    const view = renderDialog({
      filename: 'akamai-ips.txt',
      open: true,
      onOpenChange,
    })

    // Закрытие и немедленное открытие другого файла — запрос Akamai ещё в полёте.
    view.rerender(
      <ProviderEditorDialog filename={null} open={false} onOpenChange={onOpenChange} />,
    )
    view.rerender(
      <ProviderEditorDialog filename="digitalocean-ips.txt" open onOpenChange={onOpenChange} />,
    )
    await waitFor(() => expect(api.getRoutingProviderContent).toHaveBeenCalledTimes(2))

    await act(async () => {
      second.resolve(content('digitalocean-ips.txt', 'DIGITALOCEAN-CONTENT'))
    })
    await act(async () => {
      first.resolve(content('akamai-ips.txt', 'AKAMAI-CONTENT'))
    })

    const box = screen.getByRole('textbox')
    expect((box as HTMLTextAreaElement).value).toBe('DIGITALOCEAN-CONTENT')

    // Сохранение уходит в текущий файл и только с его содержимым.
    const save = screen.getByRole('button', { name: /Сохранить/ })
    expect((save as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(save)
    await waitFor(() =>
      expect(api.saveRoutingProviderContent).toHaveBeenCalledWith(
        'digitalocean-ips.txt',
        'DIGITALOCEAN-CONTENT',
      ),
    )
  })

  it('пока содержимое текущего файла не загружено, сохранение заблокировано', async () => {
    const pending = deferred<RoutingProviderContent>()
    api.getRoutingProviderContent.mockReturnValue(pending.promise)

    renderDialog({ filename: 'base-ips.txt', open: true, onOpenChange: vi.fn() })
    await waitFor(() => expect(api.getRoutingProviderContent).toHaveBeenCalledTimes(1))

    const save = screen.getByRole('button', { name: /Сохранить/ })
    expect((save as HTMLButtonElement).disabled).toBe(true)
  })

  it('ошибка загрузки текущего файла не открывает кнопку сохранения', async () => {
    const failed = deferred<RoutingProviderContent>()
    api.getRoutingProviderContent.mockReturnValue(failed.promise)

    renderDialog({ filename: 'base-ips.txt', open: true, onOpenChange: vi.fn() })
    await waitFor(() => expect(api.getRoutingProviderContent).toHaveBeenCalledTimes(1))

    await act(async () => {
      failed.reject(new Error('boom'))
    })

    await waitFor(() => {
      const save = screen.getByRole('button', { name: /Сохранить/ })
      expect((save as HTMLButtonElement).disabled).toBe(true)
    })
  })
})

describe('ProviderEditorDialog пустой текст провайдера', () => {
  it('очистка файла уходит только после подтверждения', async () => {
    api.getRoutingProviderContent.mockResolvedValue(content('custom-ips.txt', '10.0.0.0/8'))

    renderDialog({ filename: 'custom-ips.txt', open: true, onOpenChange: vi.fn() })
    const box = await screen.findByRole('textbox')
    fireEvent.change(box, { target: { value: '   ' } })

    fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))

    expect(api.saveRoutingProviderContent).not.toHaveBeenCalled()
    expect(screen.getByText(/Очистить файл провайдера/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Сохранить пустым' }))

    await waitFor(() =>
      expect(api.saveRoutingProviderContent).toHaveBeenCalledWith('custom-ips.txt', '   '),
    )
  })

  it('непустой текст сохраняется без подтверждения', async () => {
    api.getRoutingProviderContent.mockResolvedValue(content('custom-ips.txt', '10.0.0.0/8'))

    renderDialog({ filename: 'custom-ips.txt', open: true, onOpenChange: vi.fn() })
    const box = await screen.findByRole('textbox')
    fireEvent.change(box, { target: { value: '192.168.0.0/16' } })

    fireEvent.click(screen.getByRole('button', { name: /Сохранить/ }))

    await waitFor(() =>
      expect(api.saveRoutingProviderContent).toHaveBeenCalledWith('custom-ips.txt', '192.168.0.0/16'),
    )
  })
})
