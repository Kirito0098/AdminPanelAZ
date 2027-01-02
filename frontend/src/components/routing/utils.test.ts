import { describe, expect, it } from 'vitest'

import {
  getIngestKind,
  findIpv4Entries,
  parseIpv4,
  getPipelineStage,
  isReplicaTaskTerminal,
  parseProviderGeoSource,
  pendingMatchesStage,
  replicaTaskWarning,
  statusBadgeVariant,
  statusLabel,
  taskBelongsToStage,
  taskWarnings,
} from './utils'

describe('parseProviderGeoSource', () => {
  it.each([
    ['dbip:2026-12-01; ripe-as20940-geo', 'dbip', '2026-12-01', false],
    ['snapshot:dbip:2026-12-01; ripe-stat', 'dbip', '2026-12-01', true],
    ['snapshot:snapshot:dbip:2026-12-01', 'dbip', '2026-12-01', true],
    ['  dbip:2026-12-01  ', 'dbip', '2026-12-01', false],
    ['ripe-as14061-geo; ASN-pool:1', 'ripe', null, false],
    ['ripe-as14061-geo, ripe-as46652-announced; ASN-pool:1', 'ripe', null, false],
    ['ASN-pool:1, ripe-as14061-geo', 'ripe', null, false],
    ['snapshot:ripe-as14061-geo, ripe-as46652-announced; ASN-pool:1', 'ripe', null, true],
    ['dbip:2026-12-01, ripe-as20940-geo', 'dbip', '2026-12-01', false],
  ])('разбирает %s', (source, provider, version, fromSnapshot) => {
    expect(parseProviderGeoSource(source)).toEqual({ provider, version, fromSnapshot })
  })

  it.each([
    undefined,
    null,
    '',
    '   ',
    'ripe-stat',
    'dbip:not-a-date; ripe-stat',
    'dbip:2026-02-30; ripe-stat',
    'snapshot:ripe-stat',
  ])('не угадывает гео-источник для %s', (source) => {
    expect(parseProviderGeoSource(source)).toBeNull()
  })
})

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
  it('извлекает непустые предупреждения задачи и переживает мусор', () => {
    expect(
      taskWarnings({
        result: {
          warnings: [
            'HA-реплика «replica-1»: таймаут синхронизации',
            '  ',
            'HA-реплики не обновлены: SSH',
          ],
        },
      }),
    ).toEqual(['HA-реплика «replica-1»: таймаут синхронизации', 'HA-реплики не обновлены: SSH'])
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

  const warningCases: Array<
    [Parameters<typeof replicaTaskWarning>[0], { name: string; reason: string } | null]
  > = [
    [
      {
        task_id: 'task-2',
        node_name: 'replica-1',
        status: 'failed',
        error: 'SSH-туннель не поднялся',
      },
      { name: 'replica-1', reason: 'SSH-туннель не поднялся' },
    ],
    [
      { task_id: 'task-3', status: 'failed', message: 'Задача завершилась с ошибкой' },
      { name: 'task-3', reason: 'Задача завершилась с ошибкой' },
    ],
    [{ task_id: 'task-4', node_name: 'replica-1', status: 'completed' }, null],
  ]

  it.each(warningCases)(
    'строит предупреждение только для failed-задачи с именем/причиной',
    (task, expected) => {
      const warning = replicaTaskWarning(task)
      if (!expected) {
        expect(warning).toBeNull()
        return
      }
      expect(warning).toContain(expected.name)
      expect(warning).toContain(expected.reason)
    },
  )
})

describe('Поиск IPv4 по содержимому списков', () => {
  it.each([
    ['255.255.255.255', '0.0.0.0/0', ['0.0.0.0/0'], false],
    ['203.0.113.8', '203.0.113.8/32 # comment\n203.0.113.8/32', ['203.0.113.8/32'], false],
    ['192.0.2.128', '192.0.2.0/25', [], false],
    ['192.0.2.1', '!192.0.2.1\nAS64500\n192.0.2.1/33', [], true],
  ] as const)('проверяет %s в %s', (ip, content, rows, incomplete) => {
    expect(findIpv4Entries(content, parseIpv4(ip)!)).toEqual({ rows, incomplete })
  })
})
