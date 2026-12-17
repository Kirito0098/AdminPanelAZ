// @vitest-environment jsdom
import type { ReactNode } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MonitoringConnectionsList, {
  buildMonitoringConnectionRows,
} from '@/components/monitoring/MonitoringConnectionsList'
import type { OpenVpnClient } from '@/types'

const view = vi.hoisted(() => ({ desktop: false }))

vi.mock('@/components/shared/ResponsiveDataView', () => ({
  default: ({ mobile, desktop }: { mobile: ReactNode; desktop: ReactNode }) => (
    <>{view.desktop ? desktop : mobile}</>
  ),
}))

vi.mock('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({
    children,
    onSelect,
  }: {
    children: ReactNode
    onSelect?: () => void
  }) => (
    <button type="button" onClick={() => onSelect?.()}>
      {children}
    </button>
  ),
  DropdownMenuSeparator: () => null,
}))

const ROW_NODE_ID = 2

function rows() {
  const client = {
    common_name: 'bob',
    real_address: '198.51.100.10:1111',
    virtual_address: '10.8.0.2',
    bytes_received: 10,
    bytes_sent: 20,
    connected_since: '2026-12-17 10:00:00',
    connected_since_ts: 1765965600,
    profile: 'antizapret-udp',
    client_id: '101',
    node_id: ROW_NODE_ID,
    node_name: 'node-b',
    active_node_id: ROW_NODE_ID,
    active_node_name: 'node-b',
  } as OpenVpnClient
  return buildMonitoringConnectionRows([client], [], {
    showOpenVpn: true,
    showWireGuard: false,
    isWireGuardOnline: () => false,
  })
}

function renderList(onDisconnectOpenVpn: (name: string, nodeId?: number | null) => void) {
  return render(
    <MemoryRouter>
      <MonitoringConnectionsList
        rows={rows()}
        showNodeColumn
        onDisconnectOpenVpn={onDisconnectOpenVpn}
      />
    </MemoryRouter>,
  )
}

afterEach(cleanup)

describe('MonitoringConnectionsList: отключение всех устройств клиента', () => {
  it('passes the row node id from the mobile card action', () => {
    view.desktop = false
    const onDisconnect = vi.fn()

    renderList(onDisconnect)
    fireEvent.click(screen.getByRole('button', { name: /Отключить все устройства клиента/ }))

    expect(onDisconnect).toHaveBeenCalledWith('bob', ROW_NODE_ID)
  })

  it('passes the row node id from the desktop row menu', () => {
    view.desktop = true
    const onDisconnect = vi.fn()

    renderList(onDisconnect)
    fireEvent.click(screen.getByRole('button', { name: /Отключить все устройства клиента/ }))

    expect(onDisconnect).toHaveBeenCalledWith('bob', ROW_NODE_ID)
  })
})
