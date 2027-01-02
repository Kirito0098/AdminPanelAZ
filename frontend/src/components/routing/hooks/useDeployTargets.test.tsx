// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useDeployTargets } from './useDeployTargets'
import type { CidrDeployPreview } from '@/types'

function makeArgs(overrides: Partial<Parameters<typeof useDeployTargets>[0]> = {}) {
  return {
    activeNodeId: 1,
    selectedProviderFiles: ['ripe-ips.txt'],
    pendingRollbackStampRef: { current: null },
    recentRollbackStamp: null,
    lastTaskFinishedAt: 0,
    ...overrides,
  }
}

const preview: CidrDeployPreview = { success: true, message: 'Готово' }

describe('useDeployTargets', () => {
  it('после снятия последнего флажка не подставляет активный узел как цель', async () => {
    const { result } = renderHook(() => useDeployTargets(makeArgs()))
    await waitFor(() => expect(result.current.deployTargetNodeIds).toEqual([1]))
    act(() => result.current.setDeployTargetNodeIds([]))
    expect(result.current.deployTargetNodeIds).toEqual([])
    expect(result.current.deployAllOnline).toBe(false)
  })

  it('сбрасывает цели и предпросмотр при смене активного узла', async () => {
    const { result, rerender } = renderHook((args) => useDeployTargets(args), {
      initialProps: makeArgs(),
    })
    await waitFor(() => expect(result.current.deployTargetNodeIds).toEqual([1]))
    act(() => result.current.setDeployPreview(preview))
    expect(result.current.deployPreview).toEqual(preview)

    rerender(makeArgs({ activeNodeId: 2 }))

    await waitFor(() => expect(result.current.deployTargetNodeIds).toEqual([2]))
    expect(result.current.deployPreview).toBeNull()
  })

  it('сбрасывает предпросмотр после завершения задачи пайплайна', async () => {
    const { result, rerender } = renderHook((args) => useDeployTargets(args), {
      initialProps: makeArgs(),
    })
    await waitFor(() => expect(result.current.deployTargetNodeIds).toEqual([1]))
    act(() => result.current.setDeployPreview(preview))
    expect(result.current.deployPreview).toEqual(preview)

    rerender(makeArgs({ lastTaskFinishedAt: 1_700_000_000_000 }))

    await waitFor(() => expect(result.current.deployPreview).toBeNull())
  })
})
