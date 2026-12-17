import { describe, expect, it } from 'vitest'
import { scopeBulkSelection } from './nodeBulkSelection'

describe('scopeBulkSelection', () => {
  it('пересекает выбор с видимым срезом и считает выбранные только в нём', () => {
    expect(scopeBulkSelection([1, 2], [1, 2, 3, 4, 5])).toEqual({
      selectedIds: [1, 2],
      selectedCount: 2,
      visibleCount: 2,
      allSelected: true,
    })
  })

  it('игнорирует скрытые id и не считает их выбранными', () => {
    expect(scopeBulkSelection([1, 2], [3, 4, 5])).toEqual({
      selectedIds: [],
      selectedCount: 0,
      visibleCount: 2,
      allSelected: false,
    })
  })

  it('частичный выбор в видимом срезе не считается «выбрать все»', () => {
    expect(scopeBulkSelection([1, 2, 3], [1, 4])).toEqual({
      selectedIds: [1],
      selectedCount: 1,
      visibleCount: 3,
      allSelected: false,
    })
  })

  it('пустой видимый срез не считается «выбрать все»', () => {
    expect(scopeBulkSelection([], [1, 2])).toEqual({
      selectedIds: [],
      selectedCount: 0,
      visibleCount: 0,
      allSelected: false,
    })
  })
})
