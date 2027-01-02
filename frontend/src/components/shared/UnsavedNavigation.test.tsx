// @vitest-environment jsdom
import { StrictMode } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, expect, it } from 'vitest'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import { UnsavedNavigation } from './UnsavedNavigation'

afterEach(cleanup)

function Draft() {
  useUnsavedGuard(true)
  return <input />
}

it.each([-1, 1])('keeps the draft and history position until POP %i is confirmed', async (delta) => {
  const entries = ['/panel/settings', '/panel/edit?tab=a', '/panel/edit?tab=b']
  const router = createMemoryRouter(
    [{
      path: '*',
      element: (
        <>
          <UnsavedNavigation />
          <Draft />
          <Draft />
        </>
      ),
    }],
    { basename: '/panel', initialEntries: entries, initialIndex: 1 },
  )
  const address = () => router.state.location.pathname + router.state.location.search
  render(<StrictMode><RouterProvider router={router} /></StrictMode>)
  const field = screen.getAllByRole('textbox')[0]
  fireEvent.change(field, { target: { value: 'draft' } })
  await act(() => router.navigate(delta))
  const dialog = await screen.findByRole('dialog')
  fireEvent.keyDown(dialog, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(address()).toBe(entries[1])
  expect((screen.getAllByRole('textbox')[0] as HTMLInputElement).value).toBe('draft')

  await act(() => router.navigate(delta))
  fireEvent.click((await screen.findByRole('dialog')).querySelector('button[type="submit"]')!)
  await waitFor(() => expect(address()).toBe(entries[1 + delta]))
  expect(screen.queryByRole('dialog')).toBeNull()
  router.dispose()
})
