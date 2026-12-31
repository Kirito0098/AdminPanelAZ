import { WORK_NODE_HEADER } from '@/lib/expectedNode'
import { apiFetch, apiFetchResponse } from './http'
import type {
  NodeTransportOption,
  NodeTransportId,
  NodeTransportPatchBody,
  Node,
  NodeTransportPreflightResult,
  NodeMtlsStatus,
  ActiveNode,
  NodeKind,
  ProxyStatusResponse,
  NodeStatus,
  NodeRemoteHostsResponse,
  NodeOpenVpnMultihomeResponse,
  BackgroundTaskAcceptedResponse,
  NodeTransportSshFields,
  NodeSyncGroup,
  NodeSyncVerifyResult,
  HaSyncMode,
} from '../types'

export async function rotateNodeApiKey(nodeId: number) {
  return apiFetch<{ message: string; node_id: number }>(`/nodes/${nodeId}/rotate-key`, {
    method: 'POST',
  })
}

export async function listNodeTransports() {
  return apiFetch<{ items: NodeTransportOption[] }>('/nodes/transports')
}

export async function patchNodeTransport(
  nodeId: number,
  transportOrBody: NodeTransportId | NodeTransportPatchBody,
) {
  const body =
    typeof transportOrBody === 'string' ? { transport: transportOrBody } : transportOrBody
  return apiFetch<Node>(`/nodes/${nodeId}/transport`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export async function discoverSshHostKey(data: { ssh_host: string; ssh_port?: number }) {
  return apiFetch<{ fingerprint: string }>('/nodes/ssh-host-key/discover', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function preflightNodeTransport(
  nodeId: number,
  transportOrBody: NodeTransportId | NodeTransportPatchBody,
) {
  const body =
    typeof transportOrBody === 'string' ? { transport: transportOrBody } : transportOrBody
  return apiFetch<NodeTransportPreflightResult>(
    `/nodes/${nodeId}/transport/preflight`,
    {
      method: 'POST',
      body: JSON.stringify(body),
    },
  )
}

export async function getNodeMtlsStatus() {
  return apiFetch<NodeMtlsStatus>('/nodes/mtls/status')
}

export async function getNodes() {
  return apiFetch<Node[]>('/nodes')
}

/**
 * Without ``workNodeId`` the tab's own node is asked for, ``null`` asks for the main one.
 * Not ``apiFetch``: it holds refused reads until the tab knows its node, and this is how it learns.
 */
export async function getActiveNode(workNodeId?: number | null): Promise<ActiveNode> {
  const headers = workNodeId === undefined ? undefined : { [WORK_NODE_HEADER]: String(workNodeId ?? '') }
  const response = await apiFetchResponse('/nodes/active', { headers })
  return response.json()
}

export async function createNode(data: {
  name: string
  host: string
  port: number
  api_key: string
  node_kind?: NodeKind | (string & {})
  destination_ip?: string | null
  linked_vpn_node_id?: number | null
  transport?: NodeTransportId
} & NodeTransportSshFields) {
  return apiFetch<Node>('/nodes', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateNode(
  id: number,
  data: Partial<{
    name: string
    host: string
    port: number
    api_key: string
    destination_ip: string | null
    linked_vpn_node_id: number | null
    portal_label: string | null
  }>,
) {
  return apiFetch<Node>(`/nodes/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function getProxyNodeStatus(nodeId: number) {
  return apiFetch<ProxyStatusResponse>(`/nodes/${nodeId}/proxy/status`)
}

export async function putProxyNodeStatus(nodeId: number) {
  return apiFetch<ProxyStatusResponse>(`/nodes/${nodeId}/proxy/status`, {
    method: 'PUT',
  })
}

export async function putProxyDestination(nodeId: number, destinationIp: string) {
  return apiFetch<ProxyStatusResponse>(`/nodes/${nodeId}/proxy/destination`, {
    method: 'PUT',
    body: JSON.stringify({ destination_ip: destinationIp }),
  })
}

export async function deleteNode(id: number) {
  return apiFetch<{ message: string }>(`/nodes/${id}`, { method: 'DELETE' })
}

export async function checkNodeHealth(id: number) {
  return apiFetch<{
    node_id: number
    status: NodeStatus
    health: Record<string, unknown>
    last_seen_at?: string | null
  }>(`/nodes/${id}/health`, { method: 'POST' })
}

export async function activateNode(id: number) {
  return apiFetch<ActiveNode>(`/nodes/${id}/activate`, { method: 'POST' })
}

export async function getNodeRemoteHosts(nodeId: number) {
  return apiFetch<NodeRemoteHostsResponse>(`/nodes/${nodeId}/remote-hosts`)
}

export async function putNodeRemoteHosts(
  nodeId: number,
  hosts: string[],
  applyToWireguard = false,
) {
  return apiFetch<NodeRemoteHostsResponse>(`/nodes/${nodeId}/remote-hosts`, {
    method: 'PUT',
    body: JSON.stringify({ hosts, apply_to_wireguard: applyToWireguard }),
  })
}

export async function allowFirstRemoteHost(nodeId: number) {
  return apiFetch<{
    added: boolean
    host: string
    detail?: string
    warnings?: string[]
    apply_task_id?: string | null
  }>(`/nodes/${nodeId}/remote-hosts/allow-first`, { method: 'POST' })
}

export async function getNodeOpenVpnMultihome(nodeId: number) {
  return apiFetch<NodeOpenVpnMultihomeResponse>(
    `/nodes/${nodeId}/openvpn-multihome`,
  )
}

export async function putNodeOpenVpnMultihome(nodeId: number, enabled: boolean) {
  return apiFetch<NodeOpenVpnMultihomeResponse>(
    `/nodes/${nodeId}/openvpn-multihome`,
    {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    },
  )
}

export async function checkNodeUpdates(id: number) {
  return apiFetch<{
    node_id: number
    agent: Record<string, unknown>
  }>(`/nodes/${id}/updates`)
}

export async function applyNodeUpdate(id: number) {
  return apiFetch<{
    node_id: number
    success: boolean
    message: string
    restarting: boolean
    before: Record<string, unknown>
    after: Record<string, unknown>
    detail: Record<string, unknown>
    errors: string[]
  }>(`/nodes/${id}/update`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
}

export async function restartNodeAgent(id: number) {
  return apiFetch<{
    node_id: number
    success: boolean
    message: string
    restarting: boolean
  }>(`/nodes/${id}/restart-agent`, {
    method: 'POST',
  })
}

export async function rollingNodeUpdate(nodeIds: number[]) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/nodes/update-roll', {
    method: 'POST',
    body: JSON.stringify({ node_ids: nodeIds }),
  })
}

export async function getNodeSyncGroups() {
  return apiFetch<NodeSyncGroup[]>('/nodes/sync-groups')
}

export async function createNodeSyncGroup(data: {
  name: string
  shared_domain: string
  shared_domain_wireguard?: string | null
  primary_node_id: number
  replica_node_ids: number[]
  sync_mode?: HaSyncMode
}) {
  return apiFetch<NodeSyncGroup>('/nodes/sync-groups', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateNodeSyncGroup(
  id: number,
  data: Partial<{
    name: string
    shared_domain: string
    shared_domain_wireguard: string | null
    primary_node_id: number
    replica_node_ids: number[]
    sync_mode: HaSyncMode
  }>,
) {
  return apiFetch<NodeSyncGroup>(`/nodes/sync-groups/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function deleteNodeSyncGroup(id: number) {
  return apiFetch<{ message: string }>(`/nodes/sync-groups/${id}`, { method: 'DELETE' })
}

export async function setupNodeSyncGroup(id: number) {
  return apiFetch<{
    task_id: string
    group_id: number
    message: string
    queued?: boolean
    status_url?: string | null
  }>(`/nodes/sync-groups/${id}/setup`, { method: 'POST' })
}

export async function applyNodeSyncGroupSharedDomain(id: number) {
  return apiFetch<{
    task_id: string
    group_id: number
    message: string
    queued?: boolean
    status_url?: string | null
  }>(`/nodes/sync-groups/${id}/apply-shared-domain`, { method: 'POST' })
}

/** Повторить на репликах настройки, которые до них не дошли, и проверить группу. */
export async function retryNodeSyncGroupSettings(id: number) {
  return apiFetch<{ task_id: string; group_id: number; message: string }>(
    `/nodes/sync-groups/${id}/retry-settings`,
    { method: 'POST' },
  )
}

export async function verifyNodeSyncGroup(id: number) {
  return apiFetch<NodeSyncVerifyResult>(`/nodes/sync-groups/${id}/verify`, {
    method: 'POST',
  })
}
