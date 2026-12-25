import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { swapBuildDir } from './swap-build.mjs'

const fsState = vi.hoisted(() => ({ calls: 0, failOn: 0 }))

vi.mock('node:fs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs')>()
  return {
    ...actual,
    renameSync: (...args: Parameters<typeof actual.renameSync>) => {
      fsState.calls += 1
      if (fsState.calls === fsState.failOn) throw new Error('rename failed')
      return actual.renameSync(...args)
    },
  }
})

const CLI = fileURLToPath(new URL('./swap-build.mjs', import.meta.url))

function write(file: string, content: string): void {
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, content, 'utf8')
}

const tempDirs: string[] = []

afterEach(() => {
  for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true })
})

function buildPair(): { root: string; next: string; target: string } {
  const root = mkdtempSync(join(tmpdir(), 'az-swap-'))
  tempDirs.push(root)
  const next = join(root, 'dist.next')
  const target = join(root, 'dist')
  write(join(next, 'index.html'), 'new')
  write(join(next, 'assets/new-1.js'), 'new')
  write(join(target, 'index.html'), 'old')
  write(join(target, 'assets/old-1.js'), 'old')
  return { root, next, target }
}

beforeEach(() => {
  fsState.calls = 0
  fsState.failOn = 0
})

describe('swapBuildDir', () => {
  it('puts the new build in place and removes the previous one', () => {
    const { next, target } = buildPair()

    swapBuildDir(next, target)

    expect(readFileSync(join(target, 'index.html'), 'utf8')).toBe('new')
    expect(existsSync(join(target, 'assets/old-1.js'))).toBe(false)
    expect(existsSync(`${target}.old`)).toBe(false)
    expect(existsSync(next)).toBe(false)
  })

  it('leaves the served build untouched when the new build is incomplete', () => {
    const { next, target } = buildPair()
    const partial = join(next, 'partial')
    mkdirSync(partial)

    expect(() => swapBuildDir(partial, target)).toThrow('index.html is missing')
    expect(readFileSync(join(target, 'index.html'), 'utf8')).toBe('old')
    expect(existsSync(join(target, 'assets/old-1.js'))).toBe(true)
  })

  it('restores the previous build when the rename fails', () => {
    const { next, target } = buildPair()
    fsState.failOn = 2

    expect(() => swapBuildDir(next, target)).toThrow('rename failed')

    expect(readFileSync(join(target, 'index.html'), 'utf8')).toBe('old')
    expect(existsSync(join(target, 'assets/old-1.js'))).toBe(true)
    expect(readFileSync(join(next, 'index.html'), 'utf8')).toBe('new')
    expect(existsSync(`${target}.old`)).toBe(false)
  })

  it('exits non-zero with a usage line without arguments', () => {
    expect(() => execFileSync(process.execPath, [CLI], { stdio: 'pipe' })).toThrow()
    try {
      execFileSync(process.execPath, [CLI], { stdio: 'pipe' })
    } catch (error) {
      const failure = error as { status?: number; stderr?: Buffer | string }
      expect(failure.status).toBe(2)
      expect(String(failure.stderr).trim().length).toBeGreaterThan(0)
    }
  })

  it('swaps the given directories from the command line', () => {
    const { next, target } = buildPair()

    execFileSync(process.execPath, [CLI, next, target], { stdio: 'pipe' })

    expect(readFileSync(join(target, 'index.html'), 'utf8')).toBe('new')
  })

  it('exits 1 and keeps the served build when the new one is incomplete', () => {
    const { root, target } = buildPair()
    const empty = join(root, 'empty')
    mkdirSync(empty)

    try {
      execFileSync(process.execPath, [CLI, empty, target], { stdio: 'pipe' })
      throw new Error('expected a non-zero exit')
    } catch (error) {
      const failure = error as { status?: number; stderr?: Buffer | string }
      expect(failure.status).toBe(1)
      expect(String(failure.stderr)).toContain('index.html is missing')
    }

    expect(readFileSync(join(target, 'index.html'), 'utf8')).toBe('old')
  })
})
