// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import TrafficUsersView from './TrafficUsersView'
import type { TrafficUserGroup } from '@/lib/userGrouping'
import type { TrafficClientRow } from '@/types'

const mq = vi.hoisted(() => ({ matches: false }))

function row(): TrafficClientRow {
  return {
    common_name: 'ivan-phone',
    protocol_type: 'openvpn',
    owner_id: 1,
    total_received: 1024,
    total_sent: 512,
    total_bytes: 1536,
    traffic_period: 1536,
    period_received: 0,
    period_sent: 0,
    last_seen_at: '2026-12-12T10:00:00',
    is_active: true,
  } as unknown as TrafficClientRow
}

function group(): TrafficUserGroup {
  return {
    key: 'user:1',
    ownerId: 1,
    username: 'ivan',
    rows: [row()],
    configsCount: 1,
    activeConfigsCount: 1,
    protocols: ['openvpn'],
    totalReceived: 1024,
    totalSent: 512,
    totalBytes: 1536,
    trafficPeriod: 1536,
    lastSeenAt: '2026-12-12T10:00:00',
    isActive: true,
    ha: null,
  } as unknown as TrafficUserGroup
}

beforeEach(() => {
  mq.matches = false
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: mq.matches,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
})

afterEach(cleanup)

describe('TrafficUsersView: сворачивание группы с выбранным клиентом', () => {
  it('группа раскрыта выбором, но шапка её сворачивает и выбор не теряется', () => {
    render(
      <TrafficUsersView
        groups={[group()]}
        maxTotalBytes={4096}
        periodLabel="за месяц"
        selectedClient="ivan-phone"
        selectedProtocol="openvpn"
        onToggleClient={vi.fn()}
        renderDetails={() => <div>детали выбранного клиента</div>}
      />,
    )

    expect(screen.getByText('детали выбранного клиента')).toBeTruthy()

    const groupHeader = () =>
      screen
        .getAllByRole('button')
        .find((button) => button.textContent?.includes('конфигов')) as HTMLButtonElement

    fireEvent.click(groupHeader())

    expect(screen.queryByText('детали выбранного клиента')).toBeNull()

    fireEvent.click(groupHeader())

    expect(screen.getByText('детали выбранного клиента')).toBeTruthy()
  })
})
