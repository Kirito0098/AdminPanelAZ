import { describe, expect, it, vi } from 'vitest'
import { createLatestRequest, runLatest } from '@/lib/latestRequest'

describe('createLatestRequest', () => {
  it('begin() для чужого скоупа даёт проверку, которая всегда false', () => {
    const requests = createLatestRequest<number>(1)
    const isCurrent = requests.begin(2)
    expect(isCurrent()).toBe(false)
  })

  it('begin() для текущего скоупа актуален, пока не начат более новый запрос', () => {
    const requests = createLatestRequest<number>(1)
    const first = requests.begin()
    expect(first()).toBe(true)
    const second = requests.begin()
    expect(first()).toBe(false)
    expect(second()).toBe(true)
  })

  it('reset() гасит начатые запросы прежнего скоупа', () => {
    const requests = createLatestRequest<number | null>(1)
    const pending = requests.begin()
    requests.reset(2)
    expect(pending()).toBe(false)
    // Для нового скоупа запрос начинается заново.
    expect(requests.begin()()).toBe(true)
    // Для прежнего — мёртвая проверка, даже после reset на новый скоуп.
    expect(requests.begin(1)()).toBe(false)
  })

  it('reset() гасит начатые запросы даже при прежнем скоупе', () => {
    const requests = createLatestRequest<number>(1)
    const pending = requests.begin()
    requests.reset(1)
    // Консервативный контракт: после reset любой прежний ответ считается устаревшим.
    expect(pending()).toBe(false)
    expect(requests.begin()()).toBe(true)
  })
})

describe('runLatest', () => {
  it('применяет только актуальный ответ, устаревший молча отбрасывает', async () => {
    const requests = createLatestRequest<number>(1)
    const apply = vi.fn()
    const fail = vi.fn()
    const settle = vi.fn()

    let resolveFirst!: (value: string) => void
    const first = runLatest(requests, () => new Promise<string>((res) => (resolveFirst = res)), {
      apply,
      fail,
      settle,
    })
    const second = runLatest(requests, async () => 'fresh', { apply, fail, settle })

    await second
    expect(apply).toHaveBeenCalledWith('fresh')
    expect(settle).toHaveBeenCalledTimes(1)

    resolveFirst('stale')
    await first
    // Устаревший ответ не применялся и не звал settle/fail.
    expect(apply).toHaveBeenCalledTimes(1)
    expect(settle).toHaveBeenCalledTimes(1)
    expect(fail).not.toHaveBeenCalled()
  })

  it('ошибку передаёт fail только если запрос ещё актуален', async () => {
    const requests = createLatestRequest<number>(1)
    const apply = vi.fn()
    const fail = vi.fn()
    const boom = new Error('boom')
    let reject!: (err: unknown) => void
    const first = runLatest(requests, () => new Promise((_res, rej) => (reject = rej)), {
      apply,
      fail,
    })
    reject(boom)
    await first
    expect(fail).toHaveBeenCalledWith(boom)
    expect(apply).not.toHaveBeenCalled()

    const stale = runLatest(requests, () => Promise.reject(new Error('late')), { apply, fail })
    requests.reset(2)
    await stale
    expect(fail).toHaveBeenCalledTimes(1)
  })
})
