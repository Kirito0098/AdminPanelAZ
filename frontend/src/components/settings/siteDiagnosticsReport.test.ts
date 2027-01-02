import { expect, it } from 'vitest'
import type { SiteDiagnosticsStatus } from '@/types'
import { problemSteps, recordDiagnostics, type Snapshot } from './siteDiagnosticsReport'

it('keeps the last outcome per step across scopes and history eviction without changing past reports', () => {
  let history: Snapshot[] = []
  function run(id: string, status: SiteDiagnosticsStatus) {
    const step = { id, title: id, status, description: '', checks: [] }
    history = recordDiagnostics(history, {
      time: Date.now(), duration: 1, source: id,
      data: {
        service_name: 'test', install_dir: '', results: [], recommended_commands: [],
        success: status !== 'fail',
        summary: { ok: 0, warn: 0, fail: 0, has_failures: status === 'fail' },
        steps: [step, { ...step, id: 'summary' }],
      },
    })
  }
  run('http', 'fail')
  for (let i = 0; i < 13; i++) run('port', 'ok')
  expect(history).toHaveLength(12)
  expect(history.every((item) => item.source === 'port')).toBe(true)
  expect(history[0].changes).toHaveLength(1)
  run('files', 'warn')
  expect(problemSteps(history[0])).toEqual(['http', 'files'])
  run('http', 'ok')
  expect(history[0].changes).toHaveLength(2)
  expect(problemSteps(history[0])).toEqual(['files'])
  expect(problemSteps(history[1])).toEqual(['http', 'files'])
})
