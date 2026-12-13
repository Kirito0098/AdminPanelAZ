// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FeatureTogglesTab from './FeatureTogglesTab'
import type { FeatureToggleItem, ScenarioPresetItem, ScenarioResolved } from '@/types'

const toggle = (key: string, label: string, enabled = true): FeatureToggleItem => ({
  key,
  env_key: `FEATURE_${key.toUpperCase()}`,
  label,
  description: 'desc',
  default: true,
  group: 'app_module',
  icon: '⚙️',
  resource_impact_level: 'low',
  resource_impact_label: 'низкое',
  resource_savings: '',
  enabled,
  group_meta: { label: 'Модули' },
})

const preset = (key: string, label: string): ScenarioPresetItem => ({
  key,
  label,
  description: 'desc',
  active: false,
})

const resolved: ScenarioResolved = {
  key: 'custom',
  label: 'Кастомный',
  is_custom: true,
  based_on: 'home',
  changed_count: 1,
  badge_label: 'Кастомный',
  last_applied: '',
}

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  applyScenarioPreset: vi.fn(),
  clearScenarioLocks: vi.fn(),
  getFeatureToggles: vi.fn(),
  getLightHealth: vi.fn(async () => ({ started_at: '' })),
  getPanelResourceCurrent: vi.fn(async () => null),
  getPanelResourceHistory: vi.fn(async () => ({ points: [] })),
  getScenarioPresets: vi.fn(),
  previewScenarioPreset: vi.fn(),
  updateFeatureToggles: vi.fn(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ refresh: vi.fn() }),
}))
vi.mock('@/hooks/useConfirmDialog', () => ({
  useConfirmDialog: () => ({
    confirm: (options: { onConfirm?: () => Promise<void> | void }) => {
      void options.onConfirm?.()
    },
    dialogProps: { open: false },
  }),
}))

beforeEach(() => {
  sessionStorage.clear()
  api.getFeatureToggles.mockResolvedValue({
    items: [toggle('telegram', 'Telegram'), toggle('backup', 'Резервные копии')],
  })
  api.getScenarioPresets.mockResolvedValue({
    items: [preset('home', 'Домашний'), preset('commercial', 'Коммерческий')],
    resolved,
  })
  api.previewScenarioPreset.mockResolvedValue({
    preset: 'home',
    label: 'Домашний',
    will_enable: [],
    will_disable: [],
    will_enable_keys: [],
    will_disable_keys: [],
    settings_changes: {},
    summary_ru: 'Переключит модули',
  })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('FeatureTogglesTab busy guard', () => {
  it('blocks saving and other presets while a preset is being applied', async () => {
    api.applyScenarioPreset.mockReturnValue(new Promise(() => {}))
    render(<FeatureTogglesTab />)

    const moduleSwitch = await screen.findByRole('switch', { name: /Telegram/ })
    fireEvent.click(moduleSwitch)

    fireEvent.click(screen.getByText('Домашний'))

    await waitFor(() => expect(api.applyScenarioPreset).toHaveBeenCalledWith('home'))
    const saveButtons = screen.getAllByRole('button', { name: 'Сохранить изменения' })
    expect((saveButtons[0] as HTMLButtonElement).disabled).toBe(true)

    const commercialCard = screen.getByText('Коммерческий').closest('button') as HTMLButtonElement
    expect(commercialCard.disabled).toBe(true)
    expect(api.updateFeatureToggles).not.toHaveBeenCalled()
  })
})
