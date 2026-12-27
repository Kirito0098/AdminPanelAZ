// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import CustomProviderWizardDialog from './CustomProviderWizardDialog'
import type { CidrProviderInfo } from '@/types'

vi.mock('@/api/client', () => ({
  getManualCidrEntries: vi.fn(async () => ({ cidrs: [], asns: [] })),
}))

afterEach(cleanup)

it('набранный список переживает автообновление провайдеров и неудачную отправку', async () => {
  const onSubmit = vi.fn(async () => {})
  const providers = () => [{ filename: 'akamai.txt', name: 'Akamai' }] as unknown as CidrProviderInfo[]
  const dialog = (list: CidrProviderInfo[]) => (
    <CustomProviderWizardDialog
      open
      onOpenChange={() => {}}
      providers={list}
      onSubmit={onSubmit}
      onRemoveEntry={async () => true}
    />
  )
  const { rerender } = render(dialog(providers()))
  const field = screen.getByLabelText(/^CIDR/) as HTMLTextAreaElement
  fireEvent.change(field, { target: { value: '203.0.113.0/24' } })

  rerender(dialog(providers()))
  expect(field.value).toBe('203.0.113.0/24')

  fireEvent.click(screen.getByRole('button', { name: 'Добавить в БД' }))
  await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
  expect(field.value).toBe('203.0.113.0/24')
})
