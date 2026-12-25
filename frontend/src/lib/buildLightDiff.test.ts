import { describe, expect, it } from 'vitest'
import { buildLightDiff, countDiffOps } from './buildLightDiff'

const lines = (value: string) => (value ? value.split(/\r?\n/) : [])

describe('buildLightDiff', () => {
  it('returns no ops for identical content', () => {
    const result = buildLightDiff('a\nb', 'a\nb')
    expect(result.mode).toBe('myers')
    expect(result.ops).toEqual([])
  })

  it('reports a single replaced line', () => {
    const result = buildLightDiff('a\nb\nc', 'a\nX\nc')
    expect(countDiffOps(result.ops)).toEqual({ added: 1, removed: 1 })
    expect(result.ops.find((op) => op.type === 'add')).toEqual({
      type: 'add',
      lineNumber: 2,
      text: 'X',
    })
    expect(result.ops.find((op) => op.type === 'remove')).toEqual({
      type: 'remove',
      lineNumber: 2,
      text: 'b',
    })
  })

  it('reports an insertion at the start', () => {
    const result = buildLightDiff('b', 'a\nb')
    expect(countDiffOps(result.ops)).toEqual({ added: 1, removed: 0 })
    expect(result.ops[0]).toEqual({ type: 'add', lineNumber: 1, text: 'a' })
  })

  it('reports a deletion at the end', () => {
    const result = buildLightDiff('a\nb', 'a')
    expect(countDiffOps(result.ops)).toEqual({ added: 0, removed: 1 })
    expect(result.ops[0]).toEqual({ type: 'remove', lineNumber: 2, text: 'b' })
  })

  it('handles growing an empty file and emptying a file', () => {
    expect(countDiffOps(buildLightDiff('', 'x\ny').ops)).toEqual({ added: 2, removed: 0 })
    expect(countDiffOps(buildLightDiff('x\ny', '').ops)).toEqual({ added: 0, removed: 2 })
  })

  it('handles a file that is only a newline', () => {
    const result = buildLightDiff('\n', 'content')
    expect(countDiffOps(result.ops)).toEqual({ added: 1, removed: 2 })
  })

  it('keeps op text aligned with the source line numbers', () => {
    const base = 'one\ntwo\nthree\nfour'
    const current = 'one\nTWO\nthree\nfour'
    const result = buildLightDiff(base, current)
    for (const op of result.ops) {
      const source = op.type === 'add' ? lines(current) : lines(base)
      expect(op.text).toBe(source[op.lineNumber - 1])
    }
  })

  it('compares a big list exactly when few lines differ and falls back when almost all do', () => {
    const big = Array.from({ length: 20_000 }, (_, i) => `line ${i}`).join('\n')
    const edited = buildLightDiff(big, big.replace('line 250\n', ''))
    expect(edited.mode).toBe('myers')
    expect(edited.ops).toEqual([{ type: 'remove', lineNumber: 251, text: 'line 250' }])

    // Почти пустой файл против большого списка раньше занимал гигабайты памяти.
    const pasted = buildLightDiff('\n', big)
    expect(pasted.mode).toBe('indexed')
    expect(countDiffOps(pasted.ops)).toEqual({ added: 20_000, removed: 2 })
  })

  it('never emits more op lines than the two files together', () => {
    const pairs: Array<[string, string]> = [
      ['a\nb\nc\nd', 'd\nc\nb\na'],
      ['x', 'x\ny\nx'],
      ['k1\nk2\nk3', 'k1\nk3'],
    ]
    for (const [base, current] of pairs) {
      const counts = countDiffOps(buildLightDiff(base, current).ops)
      expect(counts.added).toBeLessThanOrEqual(lines(current).length)
      expect(counts.removed).toBeLessThanOrEqual(lines(base).length)
    }
  })
})
