// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import NotificationCard from './NotificationCard'
import type { NotificationItem } from '@/api/notifications'

const navigateMock = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigateMock }
})

const item: NotificationItem = {
  id: 81,
  category: 'nodes',
  level: 'info',
  event_type: 'node_offline',
  title: 'Узел недоступен',
  message: 'Узел: nl-2',
  created_at: new Date().toISOString(),
  action_payload: null,
  details: [
    { label: 'Кто', value: 'admin' },
    { label: 'Объект', value: 'ivan' },
    { label: 'Узел', value: 'node-b' },
  ],
  state: { read: false, hidden: false, snoozed_until: null },
}

function pointerSequence(element: HTMLElement) {
  fireEvent.pointerDown(element, { button: 0, ctrlKey: false, pointerType: 'mouse' })
  fireEvent.pointerUp(element, { button: 0, pointerType: 'mouse' })
  fireEvent.click(element)
}

beforeEach(() => {
  navigateMock.mockReset()
})

afterEach(cleanup)

describe('NotificationCard', () => {
  it('opens the actions menu on the page', async () => {
    const onMarkRead = vi.fn()
    render(
      <MemoryRouter>
        <NotificationCard item={item} onMarkRead={onMarkRead} />
      </MemoryRouter>,
    )

    pointerSequence(screen.getByLabelText('Действия с уведомлением'))

    fireEvent.click(await screen.findByText('Отметить прочитанным'))
    expect(onMarkRead).toHaveBeenCalledWith(81)
  })

  it('has no nested menu inside the bell popover: an inline «mark read» button instead', async () => {
    const onMarkRead = vi.fn()
    render(
      <MemoryRouter>
        <DropdownMenu open>
          <DropdownMenuTrigger asChild>
            <button type="button">bell</button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <NotificationCard item={item} compact onMarkRead={onMarkRead} />
          </DropdownMenuContent>
        </DropdownMenu>
      </MemoryRouter>,
    )

    // Вложенное меню Radix внутри меню закрывается вместе с внешним — в колоколе его быть не должно.
    expect(screen.queryByLabelText('Действия с уведомлением')).toBeNull()

    fireEvent.click(screen.getByLabelText('Отметить прочитанным'))
    expect(onMarkRead).toHaveBeenCalledWith(81)
  })

  it('hides the inline button for already read items', () => {
    render(
      <MemoryRouter>
        <NotificationCard
          item={{ ...item, state: { read: true, hidden: false, snoozed_until: null } }}
          compact
          onMarkRead={vi.fn()}
        />
      </MemoryRouter>,
    )

    expect(screen.queryByLabelText('Отметить прочитанным')).toBeNull()
  })

  it('делает заголовок отдельной кнопкой без role=button на карточке', () => {
    render(
      <MemoryRouter>
        <NotificationCard item={item} onMarkRead={vi.fn()} />
      </MemoryRouter>,
    )

    const article = document.querySelector('article')
    expect(article?.getAttribute('role')).toBeNull()
    expect(article?.getAttribute('tabindex')).toBeNull()
    expect(screen.getByRole('button', { name: 'Узел недоступен' })).toBeTruthy()
  })

  it('клик по заголовку отмечает прочитанным и ведёт по пути уведомления', () => {
    const onMarkRead = vi.fn()
    render(
      <MemoryRouter>
        <NotificationCard item={item} onMarkRead={onMarkRead} />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Узел недоступен' }))

    expect(onMarkRead).toHaveBeenCalledWith(81)
    expect(navigateMock).toHaveBeenCalledWith('/nodes')
  })

  it('Enter/Space на кнопке «Отметить прочитанным» не открывает карточку', () => {
    const onMarkRead = vi.fn()
    render(
      <MemoryRouter>
        <NotificationCard item={item} compact onMarkRead={onMarkRead} />
      </MemoryRouter>,
    )

    const markButton = screen.getByLabelText('Отметить прочитанным')
    fireEvent.keyDown(markButton, { key: 'Enter' })
    fireEvent.keyDown(markButton, { key: ' ' })

    expect(onMarkRead).not.toHaveBeenCalled()
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('не ведёт по карточке при клике по кнопке «Отметить прочитанным»', () => {
    const onMarkRead = vi.fn()
    render(
      <MemoryRouter>
        <NotificationCard item={item} compact onMarkRead={onMarkRead} />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByLabelText('Отметить прочитанным'))

    expect(onMarkRead).toHaveBeenCalledWith(81)
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('показывает уровень ошибки текстом, а не только цветом полосы', () => {
    render(
      <MemoryRouter>
        <NotificationCard item={{ ...item, level: 'error' }} onMarkRead={vi.fn()} />
      </MemoryRouter>,
    )

    expect(screen.getByText(/·\s+\S+/)).toBeTruthy()
  })
})
