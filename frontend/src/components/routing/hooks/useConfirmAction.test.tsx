// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useConfirmAction } from './useConfirmAction'

const notify = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => ({
  applyRouting: vi.fn(),
  deployCidrToNode: vi.fn(),
  generateCidrFromDb: vi.fn(),
  rollbackCidrFromBackup: vi.fn(),
  syncRoutingProviders: vi.fn(),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notify }))

describe('useConfirmAction', () => {
  it('сбрасывает выбранную копию отката, если выбор провайдеров пуст', async () => {
    const { result } = renderHook(() => {
      const [stamp, setStamp] = useState<string | null>(null)
      const confirm = useConfirmAction({
        withPipelineAction: vi.fn(async () => {}),
        withBackgroundTask: vi.fn(async () => {}),
        resolveSelectedProviderPayload: () => undefined,
        selectedProviderFiles: [],
        providersCount: 0,
        filterAntifilter: false,
        deployAllOnline: false,
        deployTargetNodeIds: [],
        setDeployPreview: vi.fn(),
        rollbackStamp: stamp,
        setRollbackStamp: setStamp,
        requestRollbackSelection: (next) => setStamp(next),
      })
      return { stamp, confirm }
    })

    act(() => result.current.confirm.requestRollback('20260101T000000Z'))
    expect(result.current.stamp).toBe('20260101T000000Z')

    await act(async () => {
      await result.current.confirm.executeConfirm()
    })

    expect(result.current.stamp).toBeNull()
  })
})
