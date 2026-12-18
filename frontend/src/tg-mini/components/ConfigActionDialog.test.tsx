// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import ConfigActionDialog, { type ConfigFeedback } from '@/tg-mini/components/ConfigActionDialog'
import type { TgMiniConfig } from '@/types'

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

const config: TgMiniConfig = {
  id: 5,
  client_name: 'ivan',
  vpn_type: 'wireguard',
  is_mine: true,
}

function dialog(feedback: ConfigFeedback | null) {
  return (
    <ConfigActionDialog
      config={config}
      files={[{ path: 'client.conf' }]}
      selectedPath="client.conf"
      onSelectedPathChange={() => {}}
      platform="android"
      onPlatformChange={() => {}}
      loading={false}
      actionLoading={false}
      feedback={feedback}
      isForeignConfig={false}
      ownerLabel={null}
      canManage={false}
      isAdmin={false}
      users={[]}
      onClose={() => {}}
      onSend={() => {}}
      onConfigDeleted={() => {}}
      onConfigUpdated={() => {}}
    />
  )
}

afterEach(() => {
  cleanup()
})

describe('ConfigActionDialog delivery result', () => {
  it('shows «Готово» only for the machine-readable success flag', () => {
    const cases: Array<{ feedback: ConfigFeedback; done: boolean }> = [
      { feedback: { tone: 'success', text: 'Отправлено', sent: false }, done: false },
      { feedback: { tone: 'success', text: 'Конфиг отправлен в Telegram', sent: false }, done: false },
      { feedback: { tone: 'success', text: 'Конфиг отправлен в Telegram', sent: true }, done: true },
      { feedback: { tone: 'success', text: 'Всё в порядке', sent: true }, done: true },
    ]
    for (const { feedback, done } of cases) {
      const view = render(dialog(feedback))
      expect(screen.queryByText('Готово') !== null).toBe(done)
      view.unmount()
    }
  })
})
