// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import NodeConnectionErrorAlert from './NodeConnectionErrorAlert'
import type { Node } from '@/types'

function node(transport: Node['transport']): Node {
  return {
    id: 1,
    name: 'node-1',
    host: '10.0.0.1',
    status: 'offline',
    node_kind: 'vpn',
    is_local: false,
    transport,
    mtls_enabled: true,
    metadata: {},
  } as unknown as Node
}

afterEach(cleanup)

describe('NodeConnectionErrorAlert: подсказка по транспорту', () => {
  it('для SSH-туннеля не советует включать mTLS', () => {
    render(<NodeConnectionErrorAlert node={node('ssh')} lastError="WRONG_VERSION_NUMBER" />)

    expect(screen.queryByText(/NODE_AGENT_MTLS_ENABLED/)).toBeNull()
    expect(screen.queryByText(/Включить mTLS/)).toBeNull()
    expect(screen.getByText(/Панель подключается к SSH-туннелю/)).toBeTruthy()
  })

  it('для HTTP без mTLS советует включить mTLS', () => {
    render(<NodeConnectionErrorAlert node={node('http')} lastError="WRONG_VERSION_NUMBER" />)

    expect(screen.getByText(/Включить mTLS/)).toBeTruthy()
  })
})
