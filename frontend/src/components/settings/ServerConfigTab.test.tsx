// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ServerConfigTab from './ServerConfigTab'

const api = vi.hoisted(() => ({ applyServerConfig: vi.fn(), getServerConfigPreview: vi.fn() }))
const trackBackgroundTask = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => api)
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => ({ trackBackgroundTask }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => ({ error: vi.fn(), success: vi.fn() }) }))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))
afterEach(cleanup)

it('confirms only failed steps still available after a partial background task failure', async () => {
  const steps = ['apt', 'systemd', 'nginx', 'ddns'].map((key) => ({ key, label: key, available: true }))
  const plan = {
    steps, pending: 1, details: {},
    sections: { add: [], change: [], keep: [], recheck: [], effect: [], remove: [] },
  }
  api.getServerConfigPreview.mockResolvedValueOnce(plan).mockResolvedValue({ ...plan, steps: steps.slice(0, 3) })
  api.applyServerConfig.mockResolvedValue({ task_id: 'job' })
  const rows = steps.map(({ key, label }, i) => ({ step: key, label, status: ['ok', 'пропущен', 'ошибка', 'ошибка'][i] }))
  trackBackgroundTask.mockImplementationOnce((_, options) => {
    options.onError({ status: 'failed', result: { success: false, rows } }, 'failed')
  })
  const verify = vi.fn()
  const { container } = render(<ServerConfigTab busy={false} applying={false} setApplying={vi.fn()} verify={verify} />)
  async function submit() {
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(dialog.querySelector('button[type="submit"]')!)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  }
  await screen.findByRole('checkbox', { name: 'apt' })
  fireEvent.click(container.querySelector('.st-foot button')!)
  await submit()
  expect(verify).toHaveBeenCalledWith(false)
  fireEvent.click(screen.getByRole('checkbox', { name: 'apt' }))
  fireEvent.click(container.querySelector('.dx-retry')!)
  expect(api.applyServerConfig).toHaveBeenCalledTimes(1)
  await submit()
  expect(api.applyServerConfig.mock.calls).toEqual([[['apt', 'systemd', 'nginx', 'ddns']], [['nginx']]])
})
