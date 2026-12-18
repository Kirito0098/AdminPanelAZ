import { describe, expect, it } from 'vitest'
import {
  buildBulkNodesScopeRequest,
  defaultBulkNodesScope,
  isBulkNodesFilterSupported,
} from './bulkNodesScope'

describe('defaultBulkNodesScope', () => {
  it('keeps "all" only for the server-card preset', () => {
    expect(
      defaultBulkNodesScope({ hasPreset: true, selectedCount: 2, filterActive: true }),
    ).toBe('all')
  })

  it('prefers selected users over an active filter', () => {
    expect(
      defaultBulkNodesScope({ hasPreset: false, selectedCount: 2, filterActive: true }),
    ).toBe('user_ids')
  })

  it('uses the active filter when nothing is selected', () => {
    expect(
      defaultBulkNodesScope({ hasPreset: false, selectedCount: 0, filterActive: true }),
    ).toBe('filter')
    expect(
      defaultBulkNodesScope({ hasPreset: false, selectedCount: 0, filterActive: false }),
    ).toBe('all')
  })
})

describe('buildBulkNodesScopeRequest', () => {
  it('sends the selected ids for user_ids mode', () => {
    expect(
      buildBulkNodesScopeRequest({
        mode: 'user_ids',
        selectedUserIds: [4, 8],
        filterUserIds: [1, 2],
      }),
    ).toEqual({ mode: 'user_ids', user_ids: [4, 8] })
  })

  it('sends the exact visible filter ids instead of a diverging server query', () => {
    expect(
      buildBulkNodesScopeRequest({
        mode: 'filter',
        selectedUserIds: [],
        filterUserIds: [7, 9],
        filterState: 'attention',
        filterQuery: '777',
      }),
    ).toEqual({ mode: 'user_ids', user_ids: [7, 9] })
  })

  it('falls back to the server filter when no visible ids are passed', () => {
    expect(
      buildBulkNodesScopeRequest({
        mode: 'filter',
        selectedUserIds: [],
        filterState: ' attention ',
        filterQuery: ' ivan ',
      }),
    ).toEqual({ mode: 'filter', state: 'attention', q: 'ivan' })
  })

  it('treats an empty visible filter list as an empty selection', () => {
    expect(
      buildBulkNodesScopeRequest({
        mode: 'filter',
        selectedUserIds: [],
        filterUserIds: [],
      }),
    ).toEqual({ mode: 'user_ids', user_ids: [] })
  })
})

describe('isBulkNodesFilterSupported', () => {
  it('accepts every active client-side filter when visible ids are provided', () => {
    expect(
      isBulkNodesFilterSupported({ filterActive: true, filterState: 'inactive', filterUserIds: [3] }),
    ).toBe(true)
    expect(
      isBulkNodesFilterSupported({ filterActive: false, filterState: 'all', filterUserIds: [3] }),
    ).toBe(false)
  })

  it('keeps the old state guard without visible ids', () => {
    expect(isBulkNodesFilterSupported({ filterState: 'attention' })).toBe(true)
    expect(isBulkNodesFilterSupported({ filterState: 'all' })).toBe(false)
    expect(isBulkNodesFilterSupported({ filterState: 'inactive' })).toBe(false)
  })
})
