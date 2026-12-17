// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CidrPipelineTab from './CidrPipelineTab'
import type { CidrDbStatus, CidrPipelineTask } from '@/types'

type TabProps = Parameters<typeof CidrPipelineTab>[0]

function baseProps(overrides: Partial<TabProps> = {}): TabProps {
  return {
    providers: [],
    cidrDb: null,
    antifilter: null,
    pipelineTask: null,
    pendingPipelineAction: null,
    nodes: [],
    deployAllOnline: false,
    deployTargetNodeIds: [],
    selectedProviderFiles: [],
    filterAntifilter: false,
    pipelineBusy: false,
    onFilterAntifilterChange: vi.fn(),
    onDeployAllOnlineChange: vi.fn(),
    onDeployTargetNodeIdsChange: vi.fn(),
    onSelectedProviderFilesChange: vi.fn(),
    onRefreshDb: vi.fn(),
    onDownloadSnapshot: vi.fn(),
    onRetryFailedProviders: vi.fn(),
    onRefreshAntifilter: vi.fn(),
    onGenerate: vi.fn(),
    onEstimate: vi.fn(),
    onDeploy: vi.fn(),
    onClearDb: vi.fn(),
    onOpenCustomWizard: vi.fn(),
    onLoadDeployPreview: vi.fn(),
    deployPreview: null,
    deployPreviewLoading: false,
    onRollback: vi.fn(),
    ...overrides,
  }
}

function partialSnapshotTask(): CidrPipelineTask {
  return {
    task_id: 'task-snapshot',
    task_type: 'cidr_db_snapshot',
    status: 'completed',
    message: 'Операция завершена',
    progress_percent: 100,
    progress_stage: 'Операция завершена',
    result: {
      success: true,
      status: 'partial',
      message:
        'Загружена готовая CIDR БД от 2026-12-16 03:00 UTC: провайдеров 1, не обновлено: 1; не загружены: ripe (пропущен)',
      providers_updated: 1,
      providers_failed: 0,
      providers_skipped: 1,
      per_provider: {
        ripe: { status: 'skipped', error: 'локальный пул обновлён позже снимка' },
        bgp: { status: 'ok', cidr_count: 10 },
      },
    },
  }
}

afterEach(cleanup)

describe('CidrPipelineTab кнопка готовой БД с GitHub', () => {
  it('пояснение к кнопке видно в тексте и связано через aria-describedby, а не только в title', () => {
    render(<CidrPipelineTab {...baseProps()} />)

    const button = screen.getByRole('button', { name: /Готовая БД с GitHub/ })
    expect(button.getAttribute('title')).toBeNull()
    const hintId = button.getAttribute('aria-describedby')
    expect(hintId).toBeTruthy()
    const hint = document.getElementById(hintId!)
    expect(hint?.textContent).toMatch(/заменяет пулы всех провайдеров/i)
  })

  it('запускает загрузку снимка только после явного подтверждения диалога', () => {
    const onDownloadSnapshot = vi.fn()
    render(<CidrPipelineTab {...baseProps({ onDownloadSnapshot })} />)

    fireEvent.click(screen.getByRole('button', { name: /Готовая БД с GitHub/ }))
    expect(onDownloadSnapshot).not.toHaveBeenCalled()

    const dialog = screen.getByRole('dialog')
    expect(dialog.textContent).toMatch(/заменит пулы всех провайдеров/i)

    fireEvent.click(screen.getByRole('button', { name: 'Загрузить с GitHub' }))
    expect(onDownloadSnapshot).toHaveBeenCalledTimes(1)
  })

  it('отмена в диалоге не запускает загрузку снимка', () => {
    const onDownloadSnapshot = vi.fn()
    render(<CidrPipelineTab {...baseProps({ onDownloadSnapshot })} />)

    fireEvent.click(screen.getByRole('button', { name: /Готовая БД с GitHub/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(onDownloadSnapshot).not.toHaveBeenCalled()
  })

  it('частичный результат снимка показывает пропущенных провайдеров с причиной', () => {
    render(<CidrPipelineTab {...baseProps({ pipelineTask: partialSnapshotTask() })} />)

    expect(screen.getByText(/Снимок загружен частично/)).toBeTruthy()
    const item = screen.getByText('ripe').closest('li')
    expect(item?.textContent).toMatch(/пропущен/i)
    expect(item?.textContent).toMatch(/локальный пул обновлён позже снимка/)
  })

  it('показывает предупреждения HA-репликации из последнего развёртывания', () => {
    const cidrDb = {
      success: true,
      providers: {},
      last_deploy: {
        status: 'completed',
        nodes_deployed: 1,
        nodes_failed: 0,
        nodes_skipped: 0,
        pushed_count: 1,
        per_node: [
          { node_id: 1, node_name: 'primary', status: 'success' },
          {
            node_id: 2,
            node_name: 'replica-1',
            status: 'warning',
            error: 'таймаут синхронизации',
          },
        ],
      },
    } as unknown as CidrDbStatus

    render(<CidrPipelineTab {...baseProps({ cidrDb })} />)

    expect(screen.getByText('Предупреждения HA-репликации')).toBeTruthy()
    expect(screen.getByText(/replica-1: таймаут синхронизации/)).toBeTruthy()
  })
})
