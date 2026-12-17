import { describe, expect, it } from 'vitest'

import {
  getIngestKind,
  getPipelineStage,
  isReplicaTaskTerminal,
  pendingMatchesStage,
  replicaTaskWarning,
  statusBadgeVariant,
  statusLabel,
  taskBelongsToStage,
  taskWarnings,
} from './utils'

describe('statusLabel', () => {
  it.each([
    ['success', 'Успех'],
    ['warning', 'Предупреждение'],
    ['skipped', 'Пропущен'],
    ['cancelled', 'Отменено'],
    ['unknown-status', 'Неизвестно'],
    ['', '—'],
    [null, '—'],
  ])('maps %s to %s', (status, expected) => {
    expect(statusLabel(status)).toBe(expected)
  })

  it('keeps the badge variant in sync with the label', () => {
    expect(statusBadgeVariant('cancelled')).toBe('outline')
    expect(statusBadgeVariant('success')).toBe('success')
    expect(statusBadgeVariant('warning')).toBe('warning')
    expect(statusBadgeVariant('unknown-status')).toBe('outline')
  })
})

describe('pendingMatchesStage', () => {
  it('rejects an empty pending action', () => {
    expect(pendingMatchesStage(null, 1)).toBe(false)
  })

  it('rejects another stage', () => {
    expect(pendingMatchesStage({ stage: 2 }, 3)).toBe(false)
  })

  it('matches stage 2 and 3 regardless of ingest kind', () => {
    expect(pendingMatchesStage({ stage: 2 }, 2, 'providers')).toBe(true)
    expect(pendingMatchesStage({ stage: 3 }, 3, 'antifilter')).toBe(true)
  })

  it('splits stage 1 by ingest kind', () => {
    expect(pendingMatchesStage({ stage: 1, ingestKind: 'antifilter' }, 1)).toBe(true)
    expect(pendingMatchesStage({ stage: 1, ingestKind: 'antifilter' }, 1, 'antifilter')).toBe(true)
    expect(pendingMatchesStage({ stage: 1, ingestKind: 'antifilter' }, 1, 'providers')).toBe(false)
    expect(pendingMatchesStage({ stage: 1 }, 1, 'providers')).toBe(false)
  })
})

describe('stage task types', () => {
  it('maps task types to numeric stages', () => {
    expect(getPipelineStage('cidr_db_refresh')).toBe(1)
    expect(getPipelineStage('cidr_db_refresh_dry_run')).toBe(1)
    expect(getPipelineStage('cidr_db_snapshot')).toBe(1)
    expect(getPipelineStage('antifilter_refresh')).toBe(1)
    expect(getPipelineStage('cidr_generate_from_db')).toBe(2)
    expect(getPipelineStage('cidr_estimate_from_db')).toBe(2)
    expect(getPipelineStage('cidr_rollback')).toBe(2)
    expect(getPipelineStage('cidr_deploy')).toBe(3)
  })

  it('taskBelongsToStage matches a running task of the same stage', () => {
    expect(taskBelongsToStage({ task_type: 'cidr_deploy' }, 3)).toBe(true)
    expect(taskBelongsToStage({ task_type: 'antifilter_refresh' }, 1, 'antifilter')).toBe(true)
    expect(taskBelongsToStage({ task_type: 'cidr_db_refresh' }, 1, 'providers')).toBe(true)
  })

  it('returns null for unknown or empty task types', () => {
    expect(getPipelineStage('doall')).toBeNull()
    expect(getPipelineStage('')).toBeNull()
    expect(getPipelineStage(undefined)).toBeNull()
    expect(getPipelineStage(null)).toBeNull()
  })

  it('rejects null tasks and tasks of another stage', () => {
    expect(taskBelongsToStage(null, 1)).toBe(false)
    expect(taskBelongsToStage({ task_type: 'cidr_deploy' }, 2)).toBe(false)
    expect(taskBelongsToStage({ task_type: 'cidr_db_refresh' }, 1, 'antifilter')).toBe(false)
  })

  it('separates ingest kinds', () => {
    expect(getIngestKind('cidr_db_refresh')).toBe('providers')
    expect(getIngestKind('cidr_db_refresh_dry_run')).toBe('providers')
    expect(getIngestKind('cidr_db_snapshot')).toBe('providers')
    expect(getIngestKind('antifilter_refresh')).toBe('antifilter')
    expect(getIngestKind('cidr_deploy')).toBeNull()
    expect(getIngestKind('')).toBeNull()
  })
})

describe('taskWarnings', () => {
  it('extracts non-empty warnings from the task result', () => {
    const task = {
      result: {
        warnings: [
          'HA-реплика «replica-1»: таймаут синхронизации',
          '  ',
          'HA-реплики не обновлены: SSH',
        ],
      },
    }
    expect(taskWarnings(task)).toEqual([
      'HA-реплика «replica-1»: таймаут синхронизации',
      'HA-реплики не обновлены: SSH',
    ])
  })

  it('returns an empty list for missing or malformed warnings', () => {
    expect(taskWarnings(null)).toEqual([])
    expect(taskWarnings({ result: {} })).toEqual([])
    expect(taskWarnings({ result: { warnings: 'string' } })).toEqual([])
  })
})

describe('replica task helpers', () => {
  it('treats only completed and failed tasks as terminal', () => {
    expect(isReplicaTaskTerminal('completed')).toBe(true)
    expect(isReplicaTaskTerminal('failed')).toBe(true)
    expect(isReplicaTaskTerminal('queued')).toBe(false)
    expect(isReplicaTaskTerminal('running')).toBe(false)
    expect(isReplicaTaskTerminal(null)).toBe(false)
  })

  it('builds a Russian warning for a failed replica task with its node name', () => {
    expect(
      replicaTaskWarning({
        task_id: 'task-2',
        node_name: 'replica-1',
        status: 'failed',
        error: 'SSH-туннель не поднялся',
      }),
    ).toBe('HA-реплика «replica-1»: не удалось применить маршрутизацию — SSH-туннель не поднялся')
  })

  it('falls back to task id and message when node name or error is missing', () => {
    expect(
      replicaTaskWarning({
        task_id: 'task-3',
        status: 'failed',
        message: 'Задача завершилась с ошибкой',
      }),
    ).toBe('HA-реплика «task-3»: не удалось применить маршрутизацию — Задача завершилась с ошибкой')
  })

  it('returns null for non-failed tasks', () => {
    expect(
      replicaTaskWarning({
        task_id: 'task-4',
        node_name: 'replica-1',
        status: 'completed',
      }),
    ).toBeNull()
  })
})
