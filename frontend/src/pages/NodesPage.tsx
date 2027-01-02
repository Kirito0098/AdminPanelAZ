import '@/components/nodes/infrastructure.css'
import '@/components/nodes/node-tools.css'
import { FleetNav, FleetOverview, RouteCheck, type RouteReport } from '@/components/nodes/Fleet'
import { loadReports, saveReport } from '@/components/nodes/routeReports'
import { Topology } from '@/components/nodes/Topology'
import FleetHistory from '@/components/nodes/FleetHistory'
import { fleetTabs, type FleetTab } from '@/components/nodes/infrastructure'
import ProxyHubView from '@/components/proxy/ProxyHubView'
import { pluralRu } from '@/lib/plural'
import { FormEvent, Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  Search,
  BellOff,
  Check,
  ExternalLink,
  Globe,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Server,
  Star,
  WifiOff,
} from 'lucide-react'
import {
  ApiError,
  checkNodeHealth,
  createNode,
  discoverSshHostKey,
  listNodeTransports,
  patchNodeTransport,
  preflightNodeTransport,
  getNodeMtlsStatus,
  rollingNodeUpdate,
  rotateNodeApiKey,
  restartNodeAgent,
  updateNode,
} from '@/api/client'
import NodeUpdateDialog from '@/components/NodeUpdateDialog'
import MtlsCaStatusAlert from '@/components/nodes/MtlsCaStatusAlert'
import NodeActions from '@/components/nodes/NodeActions'
import NodeBulkActionsBar from '@/components/nodes/NodeBulkActionsBar'
import NodeCard from '@/components/nodes/NodeCard'
import NodeOfflineNotifyCard from '@/components/nodes/NodeOfflineNotifyCard'
import NodeSyncGroupSection from '@/components/nodes/NodeSyncGroupSection'
import NodeTransportBadge from '@/components/nodes/NodeTransportBadge'
import ProxyNodePanel from '@/components/nodes/ProxyNodePanel'
import {
  formatLastSeen,
  getNodeMeta,
  getSelectedNodes,
  isWrongVersionSslError,
  mtlsSwitchCandidates,
  nodeTransportId,
  rollingUpdateCandidates,
} from '@/components/nodes/nodeHelpers'
import { isProxyNode, PROXY_DEFAULT_PORT, VPN_DEFAULT_PORT } from '@/components/nodes/nodeKind'
import ProxyLinkBadge from '@/components/proxy/ProxyLinkBadge'
import ProxyLinkSelect from '@/components/proxy/ProxyLinkSelect'
import { NodeStatusBadge, statusLabels } from '@/components/NodeSelector'
import ConfirmDialog, { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useBackgroundTaskPoll } from '@/hooks/useBackgroundTaskPoll'
import { findNodeHaMembership, isNodeHaReplica, nodeDeleteBlockedMessage, nodeHaDeleteBlockedHint } from '@/lib/nodeHa'
import {
  PROXY_LINK_NONE,
  linkedVpnNodeIdFromSelectorValue,
  proxyLinkSelectorOptions,
  resolveProxyLinkSelectorValue,
} from '@/lib/proxyLinkTarget'
import { scopeBulkSelection } from '@/lib/nodeBulkSelection'
import { formatRollingUpdateIssue, parseRollingUpdateSummary } from '@/lib/rollingUpdateSummary'
import { cn } from '@/lib/utils'
import type {
  Node,
  NodeKind,
  NodeMtlsStatus,
  NodeStatus,
  NodeTransportId,
  NodeTransportOption,
  NodeTransportPatchBody,
} from '@/types'
import { Link, Navigate } from 'react-router-dom'
import { AZ_PROXY_SH_DOCS_URL, DOCS } from '@/lib/docsUrls'

/** User guide for SSH node transport (GitHub). */
const NODE_SSH_TRANSPORT_DOCS_URL = DOCS.nodeSsh

type ConfirmAction = 'delete' | 'rotate-key' | 'enable-mtls' | 'switch-http' | 'restart-agent' | 'make-default' | null
function NodeDeletionNotes() {
  return (
    <ul className="list-disc space-y-0.5 pl-5">
      <li>
        Из панели исчезнут клиенты узла с их владельцами, сроками и лимитами, статистика трафика, теги и ссылки на
        страницы клиентов.
      </li>
      <li>VPN на сервере продолжит работать: ключи клиентов останутся действующими.</li>
      <li>Если добавить узел снова, клиенты вернутся без владельцев, сроков и истории.</li>
    </ul>
  )
}

type BulkConfirmAction = 'delete' | 'enable-mtls' | 'update-agents' | null

type SshTransportFormState = {
  ssh_host: string
  ssh_port: string
  ssh_username: string
  ssh_private_key: string
  ssh_passphrase: string
  ssh_host_key_fingerprint: string
}

const EMPTY_SSH_FORM: SshTransportFormState = {
  ssh_host: '',
  ssh_port: '22',
  ssh_username: 'root',
  ssh_private_key: '',
  ssh_passphrase: '',
  ssh_host_key_fingerprint: '',
}

export default function NodesPage() {
  const { user } = useAuth()
  const { isEnabled, features } = useFeatureModules()
  if (user?.role !== 'admin') return <Navigate to="/" replace />
  if (!isEnabled('nodes')) return features.proxy_nodes === true ? <ProxyHubView /> : <Navigate to="/" replace />
  return <Infrastructure key={JSON.stringify([user.id, user.username])} />
}

function Infrastructure() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const {
    activeNode,
    defaultNodeId,
    nodes: rawNodes,
    syncGroups,
    syncGroupsLoaded,
    syncGroupsError,
    refresh,
    refreshNodes,
    refreshSyncGroups,
    applySyncGroups,
    activate,
    makeDefault,
    deleteNode,
  } = useNode()
  const { features, isEnabled } = useFeatureModules()
  // Default-off toggle: treat missing key as disabled (isEnabled() falls back to true).
  const proxyNodesEnabled = features.proxy_nodes === true
  const nodes = proxyNodesEnabled ? rawNodes : rawNodes.filter((n) => !isProxyNode(n))
  const [reports, setReports] = useState<Record<number, RouteReport[]>>({})
  const historyEnabled = isEnabled('action_logs')
  const [params, setParams] = useSearchParams()
  const [query, setQuery] = useState('')
  const [remotesDirty, setRemotesDirty] = useState(false)
  const { confirm, dialogProps } = useConfirmDialog()
  const tab = params.get('tab')
  const view =
    fleetTabs.find((t) => t === tab && (t !== 'proxy' || proxyNodesEnabled) && (t !== 'history' || historyEnabled)) ??
    'overview'
  const focusId = Number(params.get('node'))
  const diagnose = params.get('action') === 'diagnose'
  const go = (key: FleetTab, node?: Node) => {
    const next = new URLSearchParams(params)
    next.delete('action')
    if (node) next.set('node', String(node.id))
    else next.delete('node')
    if (key === 'overview') next.delete('tab')
    else next.set('tab', key)
    if (remotesDirty && view === 'proxy' && key !== 'proxy') {
      confirm({
        title: 'Покинуть вкладку прокси?',
        description: 'Несохранённые адреса подключения будут потеряны.',
        confirmLabel: 'Выйти без сохранения',
        destructive: true,
        onConfirm: () => {
          setParams(next)
        },
      })
      return
    }
    setParams(next)
  }
  const fleet = {
    nodes,
    groups: syncGroups,
    active: activeNode,
    open: (node: Node) => go(isProxyNode(node) ? 'proxy' : 'nodes', node),
    setView: go,
    proxyEnabled: proxyNodesEnabled,
  }
  const telegramEnabled = isEnabled('telegram')
  const provisioningOn = isEnabled('user_provisioning')
  const { success, warning, error: notifyError } = useNotifications()
  // Узлы обычно уже есть в общем контексте: индикатор нужен, только когда показать нечего.
  const [loading, setLoading] = useState(() => nodes.length === 0)
  const [nodesError, setNodesError] = useState<string | null>(null)
  const [preview, setPreview] = useState(false)
  const resumeGroup = useRef<(() => void) | null>(null)
  const [showDialog, setShowDialog] = useState(false)
  const [editing, setEditing] = useState<Node | null>(null)
  const [name, setName] = useState('')
  const [portalLabel, setPortalLabel] = useState('')
  const [host, setHost] = useState('')
  const [port, setPort] = useState(VPN_DEFAULT_PORT)
  const [nodeKind, setNodeKind] = useState<NodeKind>('vpn')
  const [apiKey, setApiKey] = useState('')
  const [createTransport, setCreateTransport] = useState<NodeTransportId>('http')
  const [createSshForm, setCreateSshForm] = useState<SshTransportFormState>(EMPTY_SSH_FORM)
  const [transportOptions, setTransportOptions] = useState<NodeTransportOption[]>([
    { id: 'http', label: 'HTTP', available: true },
    { id: 'mtls', label: 'HTTPS + mTLS', available: true },
    { id: 'ssh', label: 'SSH tunnel', available: false },
  ])
  const [linkSelectorValue, setLinkSelectorValue] = useState(PROXY_LINK_NONE)
  const [submitting, setSubmitting] = useState(false)
  const [healthLoading, setHealthLoading] = useState<number | null>(null)
  const [activateLoading, setActivateLoading] = useState<number | null>(null)
  const [updateNodeTarget, setUpdateNodeTarget] = useState<Node | null>(null)
  /** mTLS молчит: сервер ждёт отдельного согласия отправить ключ узла по HTTP. */
  const [plainHttpNotice, setPlainHttpNotice] = useState<string | null>(null)
  const [confirmAction, setConfirmAction] = useState<ConfirmAction>(null)
  const [confirmTarget, setConfirmTarget] = useState<Node | null>(null)
  const [confirmLoading, setConfirmLoading] = useState(false)
  const [sshDialogNode, setSshDialogNode] = useState<Node | null>(null)
  const [sshForm, setSshForm] = useState<SshTransportFormState>(EMPTY_SSH_FORM)
  const [sshHostKeyNotice, setSshHostKeyNotice] = useState<string | null>(null)
  const [sshSubmitting, setSshSubmitting] = useState(false)
  const [discoverSshLoading, setDiscoverSshLoading] = useState(false)
  const [mtlsStatus, setMtlsStatus] = useState<NodeMtlsStatus | null>(null)
  const [selectedNodeIds, setSelectedNodeIds] = useState<number[]>([])
  const [rollingUpdating, setRollingUpdating] = useState(false)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [bulkConfirmAction, setBulkConfirmAction] = useState<BulkConfirmAction>(null)
  const [haDeleteBlockedNodes, setHaDeleteBlockedNodes] = useState<Node[]>([])
  const [statusFilter, setStatusFilter] = useState<'all' | NodeStatus>('all')
  const [refreshing, setRefreshing] = useState(false)
  const { task: rollTask, polling: rollPolling, startPoll: startRollPoll } = useBackgroundTaskPoll()

  useEffect(() => {
    setSelectedNodeIds([])
    setStatusFilter('all')
    setQuery('')
  }, [view, focusId])
  const getNodeDeleteBlockedReason = (node: Node): string | null => {
    const membership = findNodeHaMembership(node.id, syncGroups)
    if (!membership) return null
    return nodeDeleteBlockedMessage(node, membership)
  }

  // Stage 4: выдать сервер пользователям можно только standalone VPN или primary HA-группы.
  const canAssignToUsers = (node: Node): boolean => {
    if (!provisioningOn) return false
    if (isProxyNode(node)) return false
    const membership = findNodeHaMembership(node.id, syncGroups)
    if (!membership) return true
    return syncGroups.some((group) => group.primary_node_id === node.id)
  }

  const showHaDeleteBlockedDialog = (blockedNodes: Node[]) => {
    if (blockedNodes.length === 0) return
    setHaDeleteBlockedNodes(blockedNodes)
  }

  const loadMeta = useCallback(async () => {
    try {
      setMtlsStatus(await getNodeMtlsStatus())
    } catch {
      setMtlsStatus(null)
    }
  }, [])

  const reloadNodes = useCallback(async () => {
    setRefreshing(true)
    try {
      // Ошибку HA отдельно показывает syncGroupsError из NodeContext.
      const [list] = await Promise.allSettled([refreshNodes(), refreshSyncGroups()])
      if (list.status === 'rejected') throw list.reason
      setNodesError(null)
    } catch (err) {
      setNodesError(err instanceof ApiError ? err.message : 'Не удалось загрузить список узлов')
    } finally {
      setRefreshing(false)
    }
  }, [refreshNodes, refreshSyncGroups])

  const refreshAll = useCallback(async () => {
    await Promise.all([loadMeta(), reloadNodes(), refresh()])
  }, [loadMeta, reloadNodes, refresh])

  const refreshAllRef = useRef(refreshAll)
  const notifyErrorRef = useRef(notifyError)
  useEffect(() => {
    refreshAllRef.current = refreshAll
    notifyErrorRef.current = notifyError
  }, [refreshAll, notifyError])

  useEffect(() => {
    if (user?.role !== 'admin') return
    let cancelled = false
    void (async () => {
      try {
        await refreshAllRef.current()
      } catch (err) {
        notifyErrorRef.current(err instanceof ApiError ? err.message : 'Ошибка загрузки узлов')
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [user?.role])

  useEffect(() => {
    if (!showDialog || editing) return
    let cancelled = false
    listNodeTransports()
      .then((res) => {
        if (!cancelled && Array.isArray(res.items) && res.items.length > 0) {
          setTransportOptions(res.items)
        }
      })
      .catch(() => {
        /* keep defaults */
      })
    return () => {
      cancelled = true
    }
  }, [showDialog, editing])

  if (user?.role !== 'admin') {
    return <Navigate to="/" replace />
  }

  const resetDialogForm = () => {
    setEditing(null)
    setName('')
    setPortalLabel('')
    setHost('')
    setPort(VPN_DEFAULT_PORT)
    setNodeKind('vpn')
    setApiKey('')
    setCreateTransport('http')
    setCreateSshForm(EMPTY_SSH_FORM)
    setLinkSelectorValue(PROXY_LINK_NONE)
  }

  const openCreate = () => {
    resetDialogForm()
    if (view === 'proxy') handleNodeKindChange('proxy')
    setShowDialog(true)
  }

  const handleNodeKindChange = (kind: NodeKind) => {
    setNodeKind(kind)
    setPort(kind === 'proxy' ? PROXY_DEFAULT_PORT : VPN_DEFAULT_PORT)
    if (kind !== 'proxy') {
      setLinkSelectorValue(PROXY_LINK_NONE)
    }
  }

  const openEdit = (node: Node) => {
    setEditing(node)
    setName(node.name)
    setPortalLabel(node.portal_label ?? '')
    setHost(node.host)
    setPort(node.port)
    setNodeKind(isProxyNode(node) ? 'proxy' : 'vpn')
    setApiKey('')
    setLinkSelectorValue(
      isProxyNode(node) ? resolveProxyLinkSelectorValue(node.linked_vpn_node_id, nodes, syncGroups) : PROXY_LINK_NONE,
    )
    setShowDialog(true)
  }

  const closeDialog = () => {
    setPreview(false)
    resumeGroup.current?.()
    resumeGroup.current = null
    setShowDialog(false)
    resetDialogForm()
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()

    const trimmedName = name.trim()
    const trimmedHost = host.trim()

    if (!trimmedName) {
      notifyError('Укажите имя узла')
      return
    }
    if (!editing?.is_local && !trimmedHost) {
      notifyError('Укажите хост')
      return
    }
    if (!editing?.is_local && (!Number.isFinite(port) || port < 1 || port > 65535)) {
      notifyError('Укажите корректный порт (1–65535)')
      return
    }
    if (!editing && (!apiKey || apiKey.length < 8)) {
      notifyError('API-ключ обязателен (минимум 8 символов)')
      return
    }
    if (editing && !editing.is_local && apiKey && apiKey.length < 8) {
      notifyError('API-ключ должен содержать минимум 8 символов')
      return
    }

    let createSshPayload:
      | {
          ssh_host: string
          ssh_port: number
          ssh_username: string
          ssh_private_key: string
          ssh_passphrase?: string
          ssh_host_key_fingerprint: string
        }
      | undefined
    if (!editing && createTransport === 'ssh') {
      const sshHost = (createSshForm.ssh_host.trim() || trimmedHost).trim()
      const sshUsername = createSshForm.ssh_username.trim()
      const sshPrivateKey = createSshForm.ssh_private_key.trim()
      const sshPort = Number(createSshForm.ssh_port)
      if (!sshHost) {
        notifyError('Укажите SSH-хост')
        return
      }
      if (!Number.isInteger(sshPort) || sshPort < 1 || sshPort > 65535) {
        notifyError('Укажите корректный SSH-порт (1–65535)')
        return
      }
      if (!sshUsername) {
        notifyError('Укажите SSH-пользователя')
        return
      }
      if (!sshPrivateKey) {
        notifyError('Добавьте приватный SSH-ключ')
        return
      }
      const sshHostKeyFingerprint = createSshForm.ssh_host_key_fingerprint.trim()
      if (!sshHostKeyFingerprint) {
        notifyError('Получите и подтвердите отпечаток SSH-сервера')
        return
      }
      createSshPayload = {
        ssh_host: sshHost,
        ssh_port: sshPort,
        ssh_username: sshUsername,
        ssh_private_key: sshPrivateKey,
        ssh_host_key_fingerprint: sshHostKeyFingerprint,
      }
      const sshPassphrase = createSshForm.ssh_passphrase.trim()
      if (sshPassphrase) {
        createSshPayload.ssh_passphrase = sshPassphrase
      }
    }

    if (!preview) {
      setPreview(true)
      return
    }
    setSubmitting(true)
    try {
      const isProxyForm = (editing && isProxyNode(editing)) || (!editing && proxyNodesEnabled && nodeKind === 'proxy')
      const linkedVpnNodeId = isProxyForm
        ? linkedVpnNodeIdFromSelectorValue(linkSelectorValue, proxyLinkSelectorOptions(nodes, syncGroups))
        : undefined

      if (editing) {
        const portalLabelValue = isProxyForm ? undefined : portalLabel.trim() || null
        if (editing.is_local) {
          await updateNode(editing.id, {
            name: trimmedName,
            ...(portalLabelValue !== undefined ? { portal_label: portalLabelValue } : {}),
          })
        } else {
          const payload: {
            name: string
            host: string
            port: number
            api_key?: string
            linked_vpn_node_id?: number | null
            portal_label?: string | null
          } = { name: trimmedName, host: trimmedHost, port }
          if (apiKey) payload.api_key = apiKey
          if (isProxyForm) payload.linked_vpn_node_id = linkedVpnNodeId ?? null
          if (portalLabelValue !== undefined) payload.portal_label = portalLabelValue
          await updateNode(editing.id, payload)
        }
        closeDialog()
        await reloadNodes()
        success('Узел обновлён')
      } else {
        const kind = proxyNodesEnabled && nodeKind === 'proxy' ? 'proxy' : 'vpn'
        const created = await createNode({
          name: trimmedName,
          host: trimmedHost,
          port,
          api_key: apiKey,
          node_kind: kind,
          transport: createTransport,
          ...(createSshPayload || {}),
          ...(kind === 'proxy' ? { linked_vpn_node_id: linkedVpnNodeId ?? null } : {}),
        })
        closeDialog()
        await reloadNodes()
        if (created.status === 'offline') {
          const lastError = typeof created.metadata?.last_error === 'string' ? created.metadata.last_error : null
          const agentLabel = kind === 'proxy' ? 'proxy_agent' : 'node agent'
          warning(
            lastError
              ? `Узел добавлен, но агент недоступен: ${lastError}. Запустите ${agentLabel} на сервере и нажмите «Здоровье».`
              : `Узел добавлен, но агент недоступен. Запустите ${agentLabel} на сервере и нажмите «Здоровье».`,
          )
        } else {
          success(kind === 'proxy' ? 'Прокси-узел добавлен и доступен' : 'Узел добавлен и доступен')
        }
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сохранения')
    } finally {
      setSubmitting(false)
    }
  }

  const openConfirm = (action: ConfirmAction, node: Node) => {
    setConfirmAction(action)
    setConfirmTarget(node)
  }

  const closeConfirm = () => {
    setConfirmAction(null)
    setConfirmTarget(null)
    setPlainHttpNotice(null)
  }

  const closeSshDialog = () => {
    setSshDialogNode(null)
    setSshForm(EMPTY_SSH_FORM)
    setSshHostKeyNotice(null)
  }

  const openSshDialog = (node: Node) => {
    setSshDialogNode(node)
    setSshHostKeyNotice(null)
    setSshForm({
      ssh_host: (node.ssh_host || node.host || '').trim(),
      ssh_port: String(node.ssh_port || 22),
      ssh_username: (node.ssh_username || 'root').trim() || 'root',
      ssh_private_key: '',
      ssh_passphrase: '',
      ssh_host_key_fingerprint: '',
    })
  }

  const requestSshFingerprint = async (sshHost: string, sshPortRaw: string) => {
    const trimmedHost = sshHost.trim()
    const sshPort = Number(sshPortRaw)
    if (!trimmedHost) {
      notifyError('Укажите SSH-хост')
      return null
    }
    if (!Number.isInteger(sshPort) || sshPort < 1 || sshPort > 65535) {
      notifyError('Укажите корректный SSH-порт (1–65535)')
      return null
    }
    setDiscoverSshLoading(true)
    try {
      const result = await discoverSshHostKey({ ssh_host: trimmedHost, ssh_port: sshPort })
      return result.fingerprint
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось получить отпечаток SSH-сервера')
      return null
    } finally {
      setDiscoverSshLoading(false)
    }
  }

  const handleDiscoverCreateSsh = async () => {
    const fingerprint = await requestSshFingerprint(
      createSshForm.ssh_host.trim() || host.trim(),
      createSshForm.ssh_port,
    )
    if (fingerprint) {
      setCreateSshForm((prev) => ({ ...prev, ssh_host_key_fingerprint: fingerprint }))
    }
  }

  const handleDiscoverDialogSsh = async () => {
    const fingerprint = await requestSshFingerprint(sshForm.ssh_host, sshForm.ssh_port)
    if (fingerprint) {
      setSshForm((prev) => ({ ...prev, ssh_host_key_fingerprint: fingerprint }))
      setSshHostKeyNotice(
        `Сервер работает с отпечатком ${fingerprint}. Сверьте его на сервере и нажмите «Сохранить SSH», чтобы подтвердить.`,
      )
    }
  }

  const handleDelete = (node: Node) => {
    if (getNodeDeleteBlockedReason(node)) {
      showHaDeleteBlockedDialog([node])
      return
    }
    openConfirm('delete', node)
  }

  const handleRotateKey = (node: Node) => {
    openConfirm('rotate-key', node)
  }

  const handleTransportChange = (node: Node, transport: NodeTransportId) => {
    const current = nodeTransportId(node)
    if (transport === current) return
    if (transport === 'ssh') {
      if (current === 'mtls') {
        warning(
          'SSH ходит к агенту по HTTP через туннель. Если агент ещё на mTLS — сначала переведите его на обычный HTTP.',
        )
      }
      openSshDialog(node)
      return
    }
    if (transport === 'mtls') {
      if (current === 'ssh') {
        notifyError('Сначала переключите на HTTP (агент на публичном host:port), затем включите mTLS.')
        return
      }
      openConfirm('enable-mtls', node)
      return
    }
    openConfirm('switch-http', node)
  }

  const handleSshSubmit = async () => {
    const target = sshDialogNode
    if (!target) return

    const sshHost = sshForm.ssh_host.trim()
    const sshUsername = sshForm.ssh_username.trim()
    const sshPrivateKey = sshForm.ssh_private_key.trim()
    const sshPort = Number(sshForm.ssh_port)

    if (!sshHost) {
      notifyError('Укажите SSH-хост')
      return
    }
    if (!Number.isInteger(sshPort) || sshPort < 1 || sshPort > 65535) {
      notifyError('Укажите корректный SSH-порт (1–65535)')
      return
    }
    if (!sshUsername) {
      notifyError('Укажите SSH-пользователя')
      return
    }
    if (!target.ssh_key_configured && !sshPrivateKey) {
      notifyError('Добавьте приватный SSH-ключ')
      return
    }

    setSshSubmitting(true)
    try {
      const body: NodeTransportPatchBody = {
        transport: 'ssh',
        ssh_host: sshHost,
        ssh_port: sshPort,
        ssh_username: sshUsername,
      }
      const sshPassphrase = sshForm.ssh_passphrase.trim()
      if (sshPrivateKey) {
        body.ssh_private_key = sshPrivateKey
      }
      if (sshPassphrase) {
        body.ssh_passphrase = sshPassphrase
      }
      const requestedFingerprint = sshForm.ssh_host_key_fingerprint.trim()
      if (requestedFingerprint) {
        body.ssh_host_key_fingerprint = requestedFingerprint
      }
      const preflight = await preflightNodeTransport(target.id, body)
      if (!preflight.ok) {
        if (preflight.requires_host_key_confirmation && preflight.ssh_host_key_fingerprint) {
          const discovered = preflight.ssh_host_key_fingerprint
          setSshForm((prev) => ({ ...prev, ssh_host_key_fingerprint: discovered }))
          setSshHostKeyNotice(
            requestedFingerprint
              ? `Отпечаток SSH-сервера не совпадает. Сервер предлагает ${discovered}. Сверьте его на сервере (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub) и нажмите «Сохранить SSH» ещё раз, чтобы подтвердить.`
              : `Сервер работает с отпечатком ${discovered}. Сверьте его на сервере (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub) и нажмите «Сохранить SSH» ещё раз, чтобы подтвердить.`,
          )
          return
        }
        const detail = [preflight.message, preflight.hint, preflight.probe_error].filter(Boolean).join(' — ')
        notifyError(detail || 'Переключение на SSH сейчас невозможно')
        return
      }
      setSshHostKeyNotice(null)
      await patchNodeTransport(target.id, body)
      closeSshDialog()
      success(`Способ связи «${target.name}»: SSH`)
      await reloadNodes()
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        notifyError('SSH transport выключен в разделе модулей панели')
      } else {
        notifyError(err instanceof ApiError ? err.message : 'Ошибка переключения на SSH')
      }
    } finally {
      setSshSubmitting(false)
    }
  }

  const handleRestartAgent = (node: Node) => {
    openConfirm('restart-agent', node)
  }

  const handleConfirm = async () => {
    const action = confirmAction
    const target = confirmTarget
    if (!target || !action) return

    setConfirmLoading(true)
    try {
      if (action === 'delete') {
        const { message } = await deleteNode(target.id)
        closeConfirm()
        success(message)
      } else if (action === 'rotate-key') {
        await rotateNodeApiKey(target.id)
        closeConfirm()
        success(`API-ключ узла «${target.name}» обновлён`)
        await reloadNodes()
      } else if (action === 'make-default') {
        await makeDefault(target.id)
        closeConfirm()
        success(`Основной узел для пользователей: ${target.name}`)
      } else if (action === 'enable-mtls') {
        const preflight = await preflightNodeTransport(target.id, 'mtls')
        if (!preflight.ok) {
          const detail = [preflight.message, preflight.hint, preflight.probe_error].filter(Boolean).join(' — ')
          notifyError(detail || 'Включение mTLS сейчас невозможно')
          return
        }
        await patchNodeTransport(target.id, 'mtls')
        closeConfirm()
        success(
          isProxyNode(target)
            ? `Способ связи «${target.name}»: HTTPS + mTLS (сертификаты proxy_agent вручную)`
            : `Способ связи «${target.name}»: HTTPS + mTLS`,
        )
        await reloadNodes()
        setHealthLoading(target.id)
        try {
          const health = await checkNodeHealth(target.id)
          const label = statusLabels[health.status] ?? health.status
          if (health.status === 'online') {
            success(`Узел «${target.name}»: ${label}`)
          } else {
            const errDetail = typeof health.health?.error === 'string' ? health.health.error : null
            notifyError(errDetail ? `Узел «${target.name}»: ${errDetail}` : `Узел «${target.name}»: ${label}`)
          }
          await reloadNodes()
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка проверки здоровья')
        } finally {
          setHealthLoading(null)
        }
      } else if (action === 'switch-http') {
        const wasMtls = nodeTransportId(target) === 'mtls'
        const body: NodeTransportPatchBody = { transport: 'http', confirm_plain_http: plainHttpNotice !== null }
        const preflight = await preflightNodeTransport(target.id, body)
        if (!preflight.ok && preflight.requires_http_confirmation) {
          setPlainHttpNotice([preflight.message, preflight.hint].filter(Boolean).join('. '))
          return
        }
        if (!preflight.ok) {
          const detail = [preflight.message, preflight.hint, preflight.probe_error].filter(Boolean).join(' — ')
          notifyError(detail || 'Переключение на HTTP сейчас невозможно')
          return
        }
        await patchNodeTransport(target.id, body)
        closeConfirm()
        success(`Способ связи «${target.name}»: HTTP`)
        if (wasMtls && isProxyNode(target)) {
          warning('proxy_agent по-прежнему может работать с mTLS: его настройки меняются на самом сервере.')
        }
        await reloadNodes()
      } else if (action === 'restart-agent') {
        const result = await restartNodeAgent(target.id)
        closeConfirm()
        success(result.message || `Перезапуск node agent «${target.name}» запланирован`)
        if (result.restarting) {
          warning('Node agent перезапускается — подождите и выполните проверку здоровья')
        }
        await reloadNodes()
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка операции')
    } finally {
      setConfirmLoading(false)
    }
  }

  const handleHealth = async (node: Node) => {
    setHealthLoading(node.id)
    try {
      const result = await checkNodeHealth(node.id)
      const label = statusLabels[result.status] ?? result.status
      const errDetail = typeof result.health?.error === 'string' ? result.health.error : null
      if (result.status === 'online') {
        success(`Узел «${node.name}»: ${label}`)
      } else {
        notifyError(errDetail ? `Узел «${node.name}»: ${errDetail}` : `Узел «${node.name}»: ${label}`)
      }
      await reloadNodes()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка проверки')
    } finally {
      setHealthLoading(null)
    }
  }

  const handleActivate = async (node: Node) => {
    setActivateLoading(node.id)
    try {
      await activate(node.id)
      success(`Открыт узел: ${node.name}`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось открыть узел')
    } finally {
      setActivateLoading(null)
    }
  }

  const defaultNode = nodes.find((node) => node.id === defaultNodeId)
  const scoped = nodes.filter((n) => isProxyNode(n) === (view === 'proxy'))
  const onlineCount = scoped.filter((n) => n.status === 'online').length
  const offlineCount = scoped.filter((n) => n.status === 'offline').length
  const unknownCount = scoped.filter((n) => n.status === 'unknown').length
  const filteredNodes = scoped.filter(
    (n) =>
      (!focusId || n.id === focusId) &&
      (statusFilter === 'all' || n.status === statusFilter) &&
      [n.name, n.host, n.destination_ip, getNodeMeta(n).serverIp]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  )
  const resetFilters = () => {
    setStatusFilter('all')
    setQuery('')
    if (focusId) go(view)
  }
  const visibleSelection = scopeBulkSelection(
    filteredNodes.map((n) => n.id),
    selectedNodeIds,
  )
  const visibleSelectedIds = visibleSelection.selectedIds

  const toggleNodeSelection = (nodeId: number) => {
    setSelectedNodeIds((prev) => (prev.includes(nodeId) ? prev.filter((id) => id !== nodeId) : [...prev, nodeId]))
  }

  const clearNodeSelection = () => {
    setSelectedNodeIds([])
  }

  const handleRollingUpdate = async (nodeIds: number[]) => {
    if (nodeIds.length === 0) {
      notifyError('Выберите хотя бы один узел')
      return
    }
    const candidates = rollingUpdateCandidates(getSelectedNodes(nodes, nodeIds))
    if (candidates.length === 0) {
      notifyError('Обновление агентов доступно только удалённым VPN-узлам')
      return
    }
    setRollingUpdating(true)
    try {
      const result = await rollingNodeUpdate(candidates.map((node) => node.id))
      if (result.task_id) {
        startRollPoll(result.task_id, {
          onComplete: async (task) => {
            const summary = parseRollingUpdateSummary(task)
            if (summary && summary.failed.length > 0) {
              notifyError(`Обновление агентов: ошибки — ${summary.failed.map(formatRollingUpdateIssue).join('; ')}`)
              if (summary.skipped.length > 0) {
                warning(`Обновление агентов: пропущено — ${summary.skipped.map(formatRollingUpdateIssue).join('; ')}`)
              }
            } else if (summary && summary.skipped.length > 0) {
              warning(`Обновление агентов: пропущено — ${summary.skipped.map(formatRollingUpdateIssue).join('; ')}`)
            } else {
              success(task.message || 'Агенты обновлены')
            }
            setSelectedNodeIds([])
            await reloadNodes()
            setRollingUpdating(false)
          },
          onError: (_task, message) => {
            notifyError(message)
            setRollingUpdating(false)
          },
        })
        success(result.message)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось запустить обновление агентов')
      setRollingUpdating(false)
    }
  }

  const handleBulkHealth = async () => {
    const selected = getSelectedNodes(filteredNodes, visibleSelectedIds)
    if (selected.length === 0) {
      notifyError('Выберите хотя бы один узел')
      return
    }

    setBulkBusy(true)
    let online = 0
    let offline = 0
    const errors: string[] = []

    try {
      for (const node of selected) {
        try {
          const result = await checkNodeHealth(node.id)
          if (result.status === 'online') {
            online += 1
          } else {
            offline += 1
            const errDetail = typeof result.health?.error === 'string' ? result.health.error : null
            if (errDetail) {
              errors.push(`${node.name}: ${errDetail}`)
            }
          }
        } catch (err) {
          offline += 1
          errors.push(`${node.name}: ${err instanceof ApiError ? err.message : 'ошибка проверки'}`)
        }
      }

      await reloadNodes()

      if (offline === 0) {
        success(`Проверка здоровья: на связи ${online} ${pluralRu(online, ['узел', 'узла', 'узлов'])}`)
      } else if (online === 0) {
        notifyError(
          errors.length > 0
            ? `Все выбранные узлы не в сети. ${errors[0]}`
            : `Все выбранные узлы не в сети (${offline})`,
        )
      } else {
        warning(`Проверка здоровья: ${online} в сети, ${offline} не в сети`)
      }
    } finally {
      setBulkBusy(false)
    }
  }

  const openBulkConfirm = (action: BulkConfirmAction) => {
    const selected = getSelectedNodes(filteredNodes, visibleSelectedIds)
    if (action === 'delete') {
      const remoteSelected = selected.filter((node) => !node.is_local)
      if (remoteSelected.length === 0) {
        notifyError('Локальный узел нельзя удалить. Выберите удалённые узлы.')
        return
      }
      const blocked = remoteSelected.filter((node) => getNodeDeleteBlockedReason(node))
      if (blocked.length === remoteSelected.length) {
        showHaDeleteBlockedDialog(blocked)
        return
      }
      if (blocked.length > 0) {
        warning(
          `В HA-группе ${blocked.length} из ${remoteSelected.length}: эти узлы будут пропущены. Сначала расформируйте группу синхронизации.`,
        )
      }
    }
    if (action === 'enable-mtls') {
      const mtlsCandidates = mtlsSwitchCandidates(selected)
      if (mtlsCandidates.length === 0) {
        notifyError('Нет удалённых VPN-узлов на HTTP среди выбранных (SSH → сначала HTTP)')
        return
      }
    }
    setBulkConfirmAction(action)
  }

  const closeBulkConfirm = () => {
    setBulkConfirmAction(null)
  }

  const handleBulkConfirm = async () => {
    const action = bulkConfirmAction
    if (!action) return

    if (action === 'update-agents') {
      closeBulkConfirm()
      await handleRollingUpdate(visibleSelectedIds)
      return
    }

    const selected = getSelectedNodes(filteredNodes, visibleSelectedIds)
    setConfirmLoading(true)
    setBulkBusy(true)

    try {
      if (action === 'delete') {
        const remoteSelected = selected.filter((node) => !node.is_local)
        const failed: string[] = []
        const deletedIds: number[] = []
        for (const node of remoteSelected) {
          const blockedReason = getNodeDeleteBlockedReason(node)
          if (blockedReason) {
            failed.push(blockedReason)
            continue
          }
          try {
            await deleteNode(node.id)
            deletedIds.push(node.id)
          } catch (err) {
            failed.push(`${node.name}: ${err instanceof ApiError ? err.message : 'ошибка'}`)
          }
        }
        closeBulkConfirm()
        if (deletedIds.length > 0) {
          setSelectedNodeIds((prev) => prev.filter((id) => !deletedIds.includes(id)))
        }
        const deletedCount = remoteSelected.length - failed.length
        if (failed.length === 0) {
          success(`Удалено узлов: ${remoteSelected.length}`)
        } else if (deletedCount === 0) {
          const haBlocked = remoteSelected.filter((node) => getNodeDeleteBlockedReason(node))
          if (haBlocked.length > 0) {
            showHaDeleteBlockedDialog(haBlocked)
          } else {
            notifyError(failed[0] ?? 'Не удалось удалить выбранные узлы')
          }
        } else {
          notifyError(`Удалено ${deletedCount} из ${remoteSelected.length}. ${failed[0]}`)
        }
      } else if (action === 'enable-mtls') {
        const mtlsCandidates = mtlsSwitchCandidates(selected)
        let enabled = 0
        const failed: string[] = []
        const unhealthy: string[] = []
        for (const node of mtlsCandidates) {
          try {
            const preflight = await preflightNodeTransport(node.id, 'mtls')
            if (!preflight.ok) {
              failed.push(`${node.name}: ${[preflight.message, preflight.hint].filter(Boolean).join(' — ')}`)
              continue
            }
            await patchNodeTransport(node.id, 'mtls')
            try {
              const health = await checkNodeHealth(node.id)
              if (health.status === 'online') {
                enabled += 1
              } else {
                const label = statusLabels[health.status] ?? health.status
                const errDetail = typeof health.health?.error === 'string' ? health.health.error : null
                unhealthy.push(`${node.name}: ${errDetail ?? label}`)
              }
            } catch (err) {
              unhealthy.push(`${node.name}: ${err instanceof ApiError ? err.message : 'ошибка проверки здоровья'}`)
            }
          } catch (err) {
            failed.push(`${node.name}: ${err instanceof ApiError ? err.message : 'ошибка'}`)
          }
        }
        closeBulkConfirm()
        await reloadNodes()
        const issues = [...failed, ...unhealthy]
        if (issues.length === 0) {
          success(`mTLS включён на ${enabled} узл(ах)`)
        } else if (enabled === 0) {
          if (failed.length > 0) {
            notifyError(`Не удалось включить mTLS. ${failed[0]}`)
          } else {
            notifyError(`mTLS включён, но узлы не ответили: ${unhealthy.join('; ')}`)
          }
        } else {
          warning(`mTLS включён на узлах: ${enabled} из ${mtlsCandidates.length}. ${issues.join('; ')}`)
        }
      }
    } finally {
      setConfirmLoading(false)
      setBulkBusy(false)
    }
  }

  const bulkDeleteTargets = getSelectedNodes(filteredNodes, visibleSelectedIds).filter(
    (node) => !node.is_local && !getNodeDeleteBlockedReason(node),
  )

  const showMtlsStatus = Boolean(mtlsStatus && (!mtlsStatus.ready || !mtlsStatus.writable))

  return (
    <div className="fl-page">
      <PageSectionHeader
        icon={Server}
        title="Инфраструктура"
        description={
          (view === 'overview' || view === 'nodes') && (
            <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
              <span>Открыт у вас · {activeNode?.name ?? 'не выбран'}</span>
              <span className="inline-flex items-center gap-1">
                <Star size={14} className="text-primary" aria-hidden />
                Основной для пользователей · {defaultNode?.name ?? 'не выбран'}
              </span>
            </span>
          )
        }
        docsHref={view === 'proxy' ? DOCS.proxyNodes : DOCS.nodes}
        actions={
          <>
            <Button variant="outline" onClick={() => void refreshAll()} disabled={loading || refreshing}>
              <RefreshCw size={16} className={loading ? 'animate-spin' : ''} />
              Обновить
            </Button>
            <Button onClick={openCreate}>
              <Plus size={16} />
              {view === 'proxy' ? 'Добавить прокси' : 'Добавить узел'}
            </Button>
          </>
        }
      />

      <ConfirmDialogHost dialogProps={dialogProps} />
      <FleetNav view={view} setView={go} historyEnabled={historyEnabled} proxyEnabled={proxyNodesEnabled} />
      {nodesError && (
        <SettingsAlert variant="danger" title="Не удалось загрузить список узлов">
          {nodesError}
          <Button variant="outline" size="sm" onClick={() => void reloadNodes()}>
            Повторить
          </Button>
        </SettingsAlert>
      )}
      {syncGroupsError && view !== 'ha' && (
        <SettingsAlert variant="warning" title="Не удалось обновить HA-группы">
          {syncGroupsError}
          <Button variant="outline" size="sm" disabled={refreshing} onClick={() => void reloadNodes()}>
            Повторить
          </Button>
        </SettingsAlert>
      )}
      {loading && view !== 'nodes' && view !== 'proxy' && <Spinner label="Загрузка узлов…" />}
      {!loading && view === 'overview' && (!nodesError || !!nodes.length) && (
        <FleetOverview
          {...fleet}
          groupsKnown={syncGroupsLoaded && !syncGroupsError}
          diagnose={() => setParams({ action: 'diagnose' })}
        />
      )}
      {diagnose && !loading && (
        <RouteCheck
          groupsKnown={syncGroupsLoaded && !syncGroupsError}
          onReport={(report) => {
            if (!historyEnabled) return
            const result = saveReport(user, report)
            if (!result.saved) warning('Браузер не сохранил отчёт. После перезагрузки он будет недоступен.')
            setReports((prev) => ({ ...prev, [report.nodeId]: result.reports }))
          }}
          nodes={nodes}
          groups={syncGroups}
          active={activeNode}
          refresh={reloadNodes}
          close={() => {
            const next = new URLSearchParams(params)
            next.delete('action')
            setParams(next, { replace: true })
          }}
        />
      )}
      {view === 'map' &&
        !loading &&
        !syncGroupsError &&
        (syncGroupsLoaded ? <Topology {...fleet} /> : <Spinner label="Проверка состава HA-групп…" />)}
      {view === 'history' && (
        <FleetHistory
          refreshing={refreshing}
          reports={nodes.flatMap((node) =>
            reports[node.id]?.[0]?.createdAt === node.created_at && reports[node.id]
              ? reports[node.id]
              : loadReports(user, node),
          )}
          nodes={nodes}
        />
      )}
      {view === 'settings' && (
        <div className="fl-settings">
          {showMtlsStatus && mtlsStatus && <MtlsCaStatusAlert status={mtlsStatus} />}

          {telegramEnabled ? (
            <NodeOfflineNotifyCard />
          ) : (
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <BellOff size={14} aria-hidden className="shrink-0" />
              Модуль Telegram отключён — алерты offline не отправляются.{' '}
              <Link to="/settings/modules" className="underline underline-offset-2">
                Включить
              </Link>
            </p>
          )}
        </div>
      )}
      <div className="fl-settings" hidden={view !== 'ha'}>
        <NodeSyncGroupSection
          onAddNode={(resume) => {
            resumeGroup.current = resume
            openCreate()
          }}
          nodes={nodes}
          initialGroups={syncGroups}
          groupsLoaded={syncGroupsLoaded}
          groupsError={syncGroupsError}
          onGroupsChanged={applySyncGroups}
          onRetryGroups={refreshSyncGroups}
        />
      </div>
      {rollPolling && (
        <SettingsAlert variant="info" title="Обновление агентов">
          {rollTask?.progress_stage || rollTask?.message || 'Обновление узлов…'}
          {rollTask?.progress_percent != null && ` (${rollTask.progress_percent}%)`}
        </SettingsAlert>
      )}

      <InlineProgressBar
        active={
          loading ||
          refreshing ||
          healthLoading !== null ||
          confirmLoading ||
          submitting ||
          sshSubmitting ||
          rollingUpdating ||
          rollPolling ||
          bulkBusy
        }
        label={
          sshSubmitting
            ? 'Сохранение SSH...'
            : submitting
              ? 'Сохранение узла...'
              : bulkBusy
                ? 'Массовая операция...'
                : healthLoading !== null
                  ? 'Проверка здоровья узла...'
                  : confirmLoading
                    ? 'Выполнение операции...'
                    : loading
                      ? 'Загрузка узлов...'
                      : undefined
        }
      />

      {(view === 'nodes' || view === 'proxy') && (
        <Card className="fl-list">
          <CardHeader className="fl-head">
            <div className="fl-bar">
              <div className="fl-tools">
                {focusId ? (
                  <Button variant="outline" onClick={resetFilters}>
                    Показать все · {scoped.length}
                  </Button>
                ) : (
                  <label>
                    <Search size={16} />
                    <input
                      aria-label="Поиск по узлам"
                      type="search"
                      value={query}
                      placeholder="Название или IP-адрес"
                      onChange={(e) => setQuery(e.target.value)}
                    />
                  </label>
                )}
              </div>
              {scoped.length > 0 && !focusId && (
                <div
                  className="flex flex-wrap gap-1 rounded-lg border border-border/60 bg-background/80 p-1"
                  role="group"
                  aria-label="Фильтр по статусу"
                >
                  {(
                    [
                      { value: 'all' as const, label: 'Все', count: scoped.length },
                      { value: 'online' as const, label: 'В сети', count: onlineCount },
                      { value: 'offline' as const, label: 'Офлайн', count: offlineCount },
                      { value: 'unknown' as const, label: 'Нет данных', count: unknownCount },
                    ] as const
                  ).map((item) => (
                    <Button
                      key={item.value}
                      type="button"
                      aria-pressed={statusFilter === item.value}
                      size="sm"
                      variant={statusFilter === item.value ? 'secondary' : 'ghost'}
                      className={cn(
                        'h-8 gap-1.5 px-2.5 text-xs max-md:min-h-[44px] max-md:min-w-[44px]',
                        statusFilter === item.value && 'shadow-sm',
                      )}
                      onClick={() => setStatusFilter(item.value)}
                    >
                      {item.label}
                      <span className="tabular-nums text-foreground">{item.count}</span>
                    </Button>
                  ))}
                </div>
              )}
            </div>
          </CardHeader>
          <CardContent className="pt-4">
            {loading ? (
              <Spinner label="Загрузка узлов..." className="py-12" />
            ) : (
              <>
                {scoped.length === 0 ? (
                  nodesError ? null : (
                    <EmptyState
                      icon={Server}
                      title={view === 'proxy' ? 'Нет прокси' : 'Нет VPN-узлов'}
                      description={
                        view === 'proxy'
                          ? 'Добавьте прокси и укажите назначение.'
                          : 'Добавьте сервер с установленным агентом VPN.'
                      }
                      action={
                        <Button onClick={openCreate}>
                          <Plus size={16} />
                          {view === 'proxy' ? 'Добавить прокси' : 'Добавить первый узел'}
                        </Button>
                      }
                      className="py-8"
                    />
                  )
                ) : filteredNodes.length === 0 ? (
                  <EmptyState
                    icon={WifiOff}
                    title="Нет подходящих узлов"
                    description="Сбросьте фильтр или проверьте здоровье агентов"
                    action={
                      <Button variant="outline" onClick={resetFilters}>
                        Показать все
                      </Button>
                    }
                    className="py-8"
                  />
                ) : (
                  <>
                    <NodeBulkActionsBar
                      nodes={filteredNodes}
                      selectedNodeIds={selectedNodeIds}
                      bulkBusy={bulkBusy}
                      rollingUpdating={rollingUpdating}
                      rollPolling={rollPolling}
                      onSelectAll={() => setSelectedNodeIds(filteredNodes.map((n) => n.id))}
                      onClearSelection={clearNodeSelection}
                      onBulkHealth={() => void handleBulkHealth()}
                      onBulkRollingUpdate={() => openBulkConfirm('update-agents')}
                      onBulkEnableMtls={() => openBulkConfirm('enable-mtls')}
                      onBulkDelete={() => openBulkConfirm('delete')}
                    />

                    <ResponsiveDataView
                      breakpoint="wide"
                      mobile={filteredNodes.map((node) => (
                        <NodeCard
                          key={node.id}
                          node={node}
                          isActive={activeNode?.id === node.id}
                          isDefault={defaultNodeId === node.id}
                          showProxyUi={proxyNodesEnabled}
                          nodes={nodes}
                          syncGroups={syncGroups}
                          healthLoading={healthLoading === node.id}
                          activateLoading={activateLoading === node.id}
                          selected={selectedNodeIds.includes(node.id)}
                          onToggleSelect={() => toggleNodeSelection(node.id)}
                          onActivate={() => handleActivate(node)}
                          onMakeDefault={() => openConfirm('make-default', node)}
                          onHealth={() => handleHealth(node)}
                          onUpdate={() => setUpdateNodeTarget(node)}
                          onRestart={() => handleRestartAgent(node)}
                          onRotateKey={() => handleRotateKey(node)}
                          onTransportChange={(transport) => handleTransportChange(node, transport)}
                          onConfigureSsh={() => openSshDialog(node)}
                          onEdit={() => openEdit(node)}
                          onDelete={() => handleDelete(node)}
                          onAssignToUsers={
                            canAssignToUsers(node) ? () => void navigate(`/users?bulkAddNode=${node.id}`) : undefined
                          }
                          onProxyUpdated={() => void reloadNodes()}
                        />
                      ))}
                      desktop={
                        <div className="overflow-x-auto rounded-lg border border-border/50">
                          <Table>
                            <TableHeader>
                              <TableRow className="hover:bg-transparent">
                                <TableHead className="w-10 bg-muted/30">
                                  <input
                                    type="checkbox"
                                    checked={
                                      filteredNodes.length > 0 &&
                                      filteredNodes.every((n) => selectedNodeIds.includes(n.id))
                                    }
                                    ref={(el) => {
                                      if (el) {
                                        const selectedVisible = filteredNodes.filter((n) =>
                                          selectedNodeIds.includes(n.id),
                                        ).length
                                        el.indeterminate = selectedVisible > 0 && selectedVisible < filteredNodes.length
                                      }
                                    }}
                                    onChange={() => {
                                      const allVisibleSelected =
                                        filteredNodes.length > 0 &&
                                        filteredNodes.every((n) => selectedNodeIds.includes(n.id))
                                      if (allVisibleSelected) {
                                        const visibleIds = new Set(filteredNodes.map((n) => n.id))
                                        setSelectedNodeIds((prev) => prev.filter((id) => !visibleIds.has(id)))
                                      } else {
                                        setSelectedNodeIds((prev) => [
                                          ...new Set([...prev, ...filteredNodes.map((n) => n.id)]),
                                        ])
                                      }
                                    }}
                                    aria-label="Выбрать все узлы"
                                    className="h-4 w-4 rounded border"
                                  />
                                </TableHead>
                                <TableHead className="bg-muted/30">Имя</TableHead>
                                <TableHead className="bg-muted/30">Адрес</TableHead>
                                <TableHead className="bg-muted/30">IP сервера</TableHead>
                                <TableHead className="bg-muted/30">Agent</TableHead>
                                <TableHead className="bg-muted/30">Службы</TableHead>
                                <TableHead className="bg-muted/30">Статус</TableHead>
                                <TableHead className="bg-muted/30">Тип</TableHead>
                                <TableHead className="bg-muted/30">Транспорт</TableHead>
                                <TableHead className="bg-muted/30 text-right">Действия</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {filteredNodes.map((node) => {
                                const isActive = activeNode?.id === node.id
                                const meta = getNodeMeta(node)
                                const lastSeen = formatLastSeen(node.last_seen_at)
                                const address = node.is_local ? 'local' : `${node.host}:${node.port}`
                                const isProxy = isProxyNode(node)
                                const showProxyAffordance = proxyNodesEnabled && isProxy

                                return (
                                  <Fragment key={node.id}>
                                    <TableRow
                                      className={cn(
                                        'border-l-2 border-l-transparent transition-colors',
                                        isActive && 'border-l-primary bg-primary/[0.04]',
                                        node.status === 'offline' && !isActive && 'bg-destructive/[0.03]',
                                      )}
                                    >
                                      <TableCell>
                                        <input
                                          type="checkbox"
                                          checked={selectedNodeIds.includes(node.id)}
                                          onChange={() => toggleNodeSelection(node.id)}
                                          aria-label={`Выбрать ${node.name}`}
                                          className="h-4 w-4 rounded border"
                                        />
                                      </TableCell>
                                      <TableCell className="font-medium">
                                        <div className="flex flex-wrap items-center gap-2">
                                          <span className="text-[15px] font-semibold tracking-tight">{node.name}</span>
                                          {isProxy && (
                                            <Badge
                                              variant="outline"
                                              className="border-amber-500/40 text-[10px] text-amber-800 dark:text-amber-100"
                                            >
                                              Прокси
                                            </Badge>
                                          )}
                                          {isProxy && !proxyNodesEnabled && (
                                            <Badge variant="secondary" className="text-[10px]">
                                              модуль выкл
                                            </Badge>
                                          )}
                                          {showProxyAffordance && (
                                            <ProxyLinkBadge
                                              linkedVpnNodeId={node.linked_vpn_node_id}
                                              nodes={nodes}
                                              syncGroups={syncGroups}
                                              showUnlinked
                                            />
                                          )}
                                          {isActive && (
                                            <Badge variant="default" className="text-[10px]">
                                              <Check size={10} />
                                              открыт у вас
                                            </Badge>
                                          )}
                                          {defaultNodeId === node.id && (
                                            <Badge variant="secondary" className="text-[10px]">
                                              <Star size={10} />
                                              основной для пользователей
                                            </Badge>
                                          )}
                                        </div>
                                      </TableCell>
                                      <TableCell className="font-mono text-xs tabular-nums text-muted-foreground">
                                        {address}
                                      </TableCell>
                                      <TableCell className="font-mono text-xs tabular-nums">
                                        {meta.serverIp ?? '—'}
                                      </TableCell>
                                      <TableCell className="font-mono text-xs tabular-nums">
                                        {meta.agentVersion ?? '—'}
                                      </TableCell>
                                      <TableCell className="text-xs tabular-nums">
                                        {meta.servicesLabel ?? '—'}
                                      </TableCell>
                                      <TableCell>
                                        <NodeStatusBadge status={node.status} />
                                        {lastSeen && (
                                          <div className="mt-1 text-[10px] text-muted-foreground">{lastSeen}</div>
                                        )}
                                        {node.status === 'offline' && meta.lastError && (
                                          <div
                                            className="mt-1 max-w-xs text-[10px] text-destructive"
                                            title={meta.lastError}
                                          >
                                            {isWrongVersionSslError(meta.lastError)
                                              ? 'Протокол не совпал: панель и агент ходят по-разному (HTTP и HTTPS). Смените «Способ связи» в действиях узла.'
                                              : meta.lastError}
                                          </div>
                                        )}
                                      </TableCell>
                                      <TableCell>
                                        {node.is_local ? (
                                          <Badge variant="secondary">Локальный</Badge>
                                        ) : (
                                          <Badge variant="outline">
                                            <Globe size={10} />
                                            Удалённый
                                          </Badge>
                                        )}
                                      </TableCell>
                                      <TableCell>
                                        <NodeTransportBadge node={node} />
                                      </TableCell>
                                      <TableCell>
                                        <NodeActions
                                          node={node}
                                          isActive={isActive}
                                          isDefault={defaultNodeId === node.id}
                                          isReplica={isNodeHaReplica(node.id, syncGroups)}
                                          isProxy={isProxy}
                                          healthLoading={healthLoading === node.id}
                                          activateLoading={activateLoading === node.id}
                                          onActivate={() => handleActivate(node)}
                                          onMakeDefault={() => openConfirm('make-default', node)}
                                          onHealth={() => handleHealth(node)}
                                          onUpdate={() => setUpdateNodeTarget(node)}
                                          onRestart={() => handleRestartAgent(node)}
                                          onRotateKey={() => handleRotateKey(node)}
                                          onTransportChange={(transport) => handleTransportChange(node, transport)}
                                          onConfigureSsh={() => openSshDialog(node)}
                                          onEdit={() => openEdit(node)}
                                          onDelete={() => handleDelete(node)}
                                          onAssignToUsers={
                                            canAssignToUsers(node)
                                              ? () => void navigate(`/users?bulkAddNode=${node.id}`)
                                              : undefined
                                          }
                                          compact
                                        />
                                      </TableCell>
                                    </TableRow>
                                    {showProxyAffordance && (
                                      <TableRow>
                                        <TableCell colSpan={10} className="bg-muted/20 py-3">
                                          <ProxyNodePanel
                                            node={node}
                                            nodes={nodes}
                                            syncGroups={syncGroups}
                                            onUpdated={() => void reloadNodes()}
                                          />
                                        </TableCell>
                                      </TableRow>
                                    )}
                                  </Fragment>
                                )
                              })}
                            </TableBody>
                          </Table>
                        </div>
                      }
                      mobileClassName="space-y-4"
                      desktopClassName="overflow-x-auto"
                    />
                  </>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}
      {view === 'proxy' && !loading && (
        <ProxyHubView embedded onDirtyChange={setRemotesDirty} proxyId={focusId || undefined} />
      )}
      <Dialog
        open={showDialog}
        onOpenChange={(open) => {
          if (!open && !submitting) closeDialog()
        }}
      >
        <DialogContent
          className={cn(
            'nx-node flex flex-col gap-0 overflow-hidden p-0 sm:max-w-lg',
            !editing && createTransport === 'ssh' && 'sm:max-w-xl',
          )}
        >
          <DialogHeader className="space-y-1 border-b border-border/60 px-6 py-4">
            <DialogTitle className="flex items-center gap-2">
              {editing ? <Pencil size={18} /> : <Plus size={18} />}
              {nodeKind === 'proxy'
                ? editing
                  ? 'Изменить прокси'
                  : 'Добавить прокси'
                : editing
                  ? 'Изменить VPN-узел'
                  : 'Добавить VPN-узел'}
            </DialogTitle>
            <DialogDescription>
              {editing
                ? editing.is_local
                  ? 'Только отображаемое имя'
                  : isProxyNode(editing)
                    ? 'Параметры proxy_agent'
                    : 'Параметры node agent'
                : proxyNodesEnabled && nodeKind === 'proxy'
                  ? 'Подключение к proxy_agent'
                  : 'Подключение к node agent'}
            </DialogDescription>
          </DialogHeader>

          <form noValidate onSubmit={handleSubmit} className="flex min-h-0 flex-col">
            <div className="fl-step px-6 py-3" role="status">
              <strong>{preview ? '2 из 2 · Проверка параметров' : '1 из 2 · Параметры узла'}</strong>
            </div>
            {preview && (
              <div className="fl-preview overflow-y-auto">
                <div className="nx-summary">
                  <b>
                    {name.trim()} · {nodeKind === 'proxy' ? 'Прокси' : 'VPN'}
                  </b>
                  {editing && editing.name !== name.trim() && <p>Прежнее имя · {editing.name}</p>}
                  {editing && !editing.is_local && (editing.host !== host || editing.port !== port) && (
                    <p>
                      Было · {editing.host}:{editing.port}
                    </p>
                  )}
                  {editing && nodeKind === 'vpn' && <p>Имя в портале · {portalLabel.trim() || name.trim()}</p>}
                  {nodeKind === 'proxy' && (
                    <p>
                      Привязка ·{' '}
                      {proxyLinkSelectorOptions(nodes, syncGroups).find((opt) => opt.key === linkSelectorValue)
                        ?.label || 'нет'}
                    </p>
                  )}
                  <p>
                    {editing?.is_local
                      ? 'Локальный сервер'
                      : host.trim() + ':' + port + ' · ' + (editing?.transport || createTransport).toUpperCase()}
                  </p>
                  {editing && !editing.is_local && <p>{apiKey ? 'Ключ будет заменён' : 'Ключ сохранится'}</p>}
                </div>
              </div>
            )}
            <div hidden={preview} className="nx-fields space-y-5 overflow-y-auto px-6 py-4">
              {!editing && (
                <div className={cn('grid gap-3', proxyNodesEnabled ? 'sm:grid-cols-2' : 'grid-cols-1')}>
                  {proxyNodesEnabled && (
                    <div className="grid gap-1.5">
                      <Label htmlFor="node-kind" className="text-xs text-muted-foreground">
                        Тип
                      </Label>
                      <Select value={nodeKind} onValueChange={(value) => handleNodeKindChange(value as NodeKind)}>
                        <SelectTrigger id="node-kind">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="vpn">VPN</SelectItem>
                          <SelectItem value="proxy">Прокси</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  )}
                  <div className="grid gap-1.5">
                    <Label htmlFor="node-transport" className="text-xs text-muted-foreground">
                      Способ связи
                    </Label>
                    <Select
                      value={createTransport}
                      onValueChange={(value) => {
                        const next = value as NodeTransportId
                        const opt = transportOptions.find((item) => item.id === next)
                        if (!opt?.available) return
                        setCreateTransport(next)
                        if (next === 'ssh') {
                          setCreateSshForm((prev) => ({
                            ...prev,
                            ssh_host: prev.ssh_host || host.trim(),
                          }))
                        }
                      }}
                      disabled={submitting}
                    >
                      <SelectTrigger id="node-transport">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {transportOptions.map((item) => (
                          <SelectItem
                            key={item.id}
                            value={item.id}
                            disabled={!item.available}
                            title={item.available ? item.label : 'Модуль отключён'}
                          >
                            {item.label}
                            {!item.available ? ' (выкл.)' : ''}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              )}

              {!editing && nodeKind === 'vpn' && createTransport === 'http' && (
                <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-900 dark:text-amber-100">
                  <p className="font-medium">HTTP — связь открытым текстом</p>
                  <p className="mt-1">
                    API-ключ и данные узла идут без шифрования. Агент должен быть доступен панели на порту{' '}
                    {VPN_DEFAULT_PORT}. После добавления переключите узел на «HTTPS + mTLS» — панель сама выдаст
                    сертификаты, — или выберите SSH-туннель.
                  </p>
                </div>
              )}
              {!editing && nodeKind === 'vpn' && createTransport === 'mtls' && (
                <p className="text-xs text-muted-foreground">
                  После добавления панель попробует выдать сертификаты по HTTP (порт {VPN_DEFAULT_PORT}).
                </p>
              )}
              {!editing && proxyNodesEnabled && nodeKind === 'proxy' && (
                <p className="text-xs text-muted-foreground">
                  Сначала{' '}
                  <a
                    href={AZ_PROXY_SH_DOCS_URL}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium underline underline-offset-2"
                  >
                    proxy.sh
                  </a>
                  , затем proxy_agent на порту {PROXY_DEFAULT_PORT}.
                </p>
              )}
              {editing?.is_local && (
                <p className="text-xs text-muted-foreground">Хост и порт локального узла задаёт панель.</p>
              )}
              {editing && !editing.is_local && (
                <p className="text-xs text-muted-foreground">API-ключ оставьте пустым, если не меняете.</p>
              )}

              <section className="space-y-3">
                <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Узел</p>
                <div className="grid gap-3">
                  <div className="grid gap-1.5">
                    <Label htmlFor="node-name">Имя</Label>
                    <Input
                      id="node-name"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder={
                        editing?.is_local ? 'Локальный сервер' : nodeKind === 'proxy' ? 'proxy-ru-1' : 'vpn-eu-1'
                      }
                    />
                  </div>
                  {editing && !isProxyNode(editing) && (
                    <div className="grid gap-1.5">
                      <Label htmlFor="node-portal-label">Название в портале</Label>
                      <Input
                        id="node-portal-label"
                        aria-describedby="node-portal-label-hint"
                        value={portalLabel}
                        maxLength={128}
                        onChange={(e) => setPortalLabel(e.target.value)}
                        placeholder={name.trim() || 'Нидерланды'}
                      />
                      <p id="node-portal-label-hint" className="text-xs text-muted-foreground">
                        Так узел увидят клиенты. Если пусто — используется имя
                      </p>
                    </div>
                  )}
                  {!editing?.is_local && (
                    <>
                      <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
                        <div className="grid gap-1.5">
                          <Label htmlFor="node-host">
                            {createTransport === 'ssh' && !editing ? 'Адрес (отображение)' : 'Хост'}
                          </Label>
                          <Input
                            id="node-host"
                            value={host}
                            onChange={(e) => {
                              const next = e.target.value
                              setHost(next)
                              if (!editing && createTransport === 'ssh' && !createSshForm.ssh_host.trim()) {
                                setCreateSshForm((prev) => ({ ...prev, ssh_host: next }))
                              }
                            }}
                            placeholder="vpn.example.com"
                          />
                        </div>
                        <div className="grid gap-1.5">
                          <Label htmlFor="node-port">Порт</Label>
                          <Input
                            id="node-port"
                            type="number"
                            min={1}
                            max={65535}
                            value={port}
                            onChange={(e) => setPort(Number(e.target.value))}
                            className="tabular-nums"
                          />
                        </div>
                      </div>
                      <div className="grid gap-1.5">
                        <Label htmlFor="node-key">API-ключ</Label>
                        <Input
                          id="node-key"
                          type="password"
                          value={apiKey}
                          onChange={(e) => setApiKey(e.target.value)}
                          placeholder={editing ? 'Не менять' : 'Минимум 8 символов'}
                        />
                      </div>
                    </>
                  )}
                  {((editing && isProxyNode(editing)) || (!editing && proxyNodesEnabled && nodeKind === 'proxy')) && (
                    <ProxyLinkSelect
                      value={linkSelectorValue}
                      onChange={setLinkSelectorValue}
                      nodes={nodes}
                      syncGroups={syncGroups}
                      disabled={submitting}
                      orphanNodeId={editing?.linked_vpn_node_id ?? null}
                    />
                  )}
                </div>
              </section>

              {!editing && createTransport === 'ssh' && (
                <section className="space-y-3 rounded-lg border border-border/70 bg-muted/15 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">SSH-туннель</p>
                    <a
                      href={NODE_SSH_TRANSPORT_DOCS_URL}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-xs font-medium text-primary underline-offset-2 hover:underline"
                    >
                      Инструкция
                      <ExternalLink size={11} aria-hidden />
                    </a>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Агент на 127.0.0.1:{VPN_DEFAULT_PORT} · публичный ключ в authorized_keys
                  </p>
                  <div className="grid gap-3 sm:grid-cols-[1fr_5.5rem]">
                    <div className="grid gap-1.5">
                      <Label htmlFor="create-ssh-host">SSH-хост</Label>
                      <Input
                        id="create-ssh-host"
                        value={createSshForm.ssh_host}
                        onChange={(e) =>
                          setCreateSshForm((prev) => ({
                            ...prev,
                            ssh_host: e.target.value,
                            ssh_host_key_fingerprint: '',
                          }))
                        }
                        placeholder={host || '203.0.113.10'}
                        disabled={submitting}
                      />
                    </div>
                    <div className="grid gap-1.5">
                      <Label htmlFor="create-ssh-port">Порт</Label>
                      <Input
                        id="create-ssh-port"
                        type="number"
                        min={1}
                        max={65535}
                        value={createSshForm.ssh_port}
                        onChange={(e) =>
                          setCreateSshForm((prev) => ({
                            ...prev,
                            ssh_port: e.target.value,
                            ssh_host_key_fingerprint: '',
                          }))
                        }
                        placeholder="22"
                        className="tabular-nums"
                        disabled={submitting}
                      />
                    </div>
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="create-ssh-username">Пользователь</Label>
                    <Input
                      id="create-ssh-username"
                      value={createSshForm.ssh_username}
                      onChange={(e) => setCreateSshForm((prev) => ({ ...prev, ssh_username: e.target.value }))}
                      placeholder="root"
                      disabled={submitting}
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="create-ssh-private-key">Приватный ключ</Label>
                    <Textarea
                      id="create-ssh-private-key"
                      value={createSshForm.ssh_private_key}
                      onChange={(e) => setCreateSshForm((prev) => ({ ...prev, ssh_private_key: e.target.value }))}
                      placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
                      className="min-h-28 font-mono text-xs"
                      disabled={submitting}
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="create-ssh-passphrase">Passphrase</Label>
                    <Input
                      id="create-ssh-passphrase"
                      type="password"
                      value={createSshForm.ssh_passphrase}
                      onChange={(e) => setCreateSshForm((prev) => ({ ...prev, ssh_passphrase: e.target.value }))}
                      placeholder="Необязательно"
                      disabled={submitting}
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Label htmlFor="create-ssh-host-key-fingerprint">Отпечаток SSH-сервера (SHA256)</Label>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => void handleDiscoverCreateSsh()}
                        disabled={submitting || discoverSshLoading}
                      >
                        {discoverSshLoading ? <Loader2 size={14} className="animate-spin" /> : null}
                        Получить отпечаток
                      </Button>
                    </div>
                    <Input
                      id="create-ssh-host-key-fingerprint"
                      value={createSshForm.ssh_host_key_fingerprint}
                      onChange={(e) =>
                        setCreateSshForm((prev) => ({
                          ...prev,
                          ssh_host_key_fingerprint: e.target.value,
                        }))
                      }
                      placeholder="SHA256:…"
                      className="font-mono text-xs"
                      disabled={submitting}
                    />
                    <p className="text-xs text-muted-foreground">
                      Сверьте с сервером: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
                    </p>
                  </div>
                </section>
              )}
            </div>

            <DialogFooter className="border-t border-border/60 bg-muted/10 px-6 py-3 sm:justify-end">
              <Button type="button" variant="outline" onClick={closeDialog} disabled={submitting}>
                Отмена
              </Button>
              {preview && (
                <Button type="button" variant="outline" onClick={() => setPreview(false)} disabled={submitting}>
                  Назад
                </Button>
              )}
              <Button type="submit" disabled={submitting}>
                {submitting ? (
                  <>
                    <Loader2 size={16} className="animate-spin" />
                    Сохранение...
                  </>
                ) : !preview ? (
                  'Проверить'
                ) : editing ? (
                  'Сохранить'
                ) : (
                  <>
                    <Plus size={16} />
                    Добавить
                  </>
                )}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={!!sshDialogNode}
        onOpenChange={(open) => {
          if (!open && !sshSubmitting) closeSshDialog()
        }}
        title="Переключить на SSH?"
        description={
          sshDialogNode ? (
            <>
              Узел: <strong>{sshDialogNode.name}</strong>
            </>
          ) : undefined
        }
        confirmLabel="Сохранить SSH"
        loading={sshSubmitting}
        onConfirm={handleSshSubmit}
        className="max-w-xl"
      >
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground">Туннель к agent на 127.0.0.1 · порт узла</p>
            <a
              href={NODE_SSH_TRANSPORT_DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-xs font-medium text-primary underline-offset-2 hover:underline"
            >
              Инструкция
              <ExternalLink size={11} aria-hidden />
            </a>
          </div>
          <div className="grid gap-3 sm:grid-cols-[1fr_5.5rem]">
            <div className="grid gap-1.5">
              <Label htmlFor="ssh-host">SSH-хост</Label>
              <Input
                id="ssh-host"
                value={sshForm.ssh_host}
                onChange={(e) => {
                  setSshForm((prev) => ({
                    ...prev,
                    ssh_host: e.target.value,
                    ssh_host_key_fingerprint: '',
                  }))
                  setSshHostKeyNotice(null)
                }}
                placeholder={sshDialogNode?.host || '203.0.113.10'}
                disabled={sshSubmitting}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="ssh-port">Порт</Label>
              <Input
                id="ssh-port"
                type="number"
                min={1}
                max={65535}
                value={sshForm.ssh_port}
                onChange={(e) => {
                  setSshForm((prev) => ({
                    ...prev,
                    ssh_port: e.target.value,
                    ssh_host_key_fingerprint: '',
                  }))
                  setSshHostKeyNotice(null)
                }}
                placeholder="22"
                className="tabular-nums"
                disabled={sshSubmitting}
              />
            </div>
          </div>

          <div className="grid gap-1.5">
            <Label htmlFor="ssh-username">Пользователь</Label>
            <Input
              id="ssh-username"
              value={sshForm.ssh_username}
              onChange={(e) => setSshForm((prev) => ({ ...prev, ssh_username: e.target.value }))}
              placeholder="root"
              disabled={sshSubmitting}
            />
          </div>

          <div className="grid gap-1.5">
            <Label htmlFor="ssh-private-key">Приватный ключ</Label>
            <Textarea
              id="ssh-private-key"
              value={sshForm.ssh_private_key}
              onChange={(e) => setSshForm((prev) => ({ ...prev, ssh_private_key: e.target.value }))}
              placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
              className="min-h-28 font-mono text-xs"
              disabled={sshSubmitting}
            />
            <p className="text-xs text-muted-foreground">
              {sshDialogNode?.ssh_key_configured
                ? 'Ключ сохранён — оставьте пустым, чтобы не менять'
                : 'Обязателен при первом переключении на SSH'}
            </p>
          </div>

          <div className="grid gap-1.5">
            <Label htmlFor="ssh-passphrase">Passphrase</Label>
            <Input
              id="ssh-passphrase"
              type="password"
              value={sshForm.ssh_passphrase}
              onChange={(e) => setSshForm((prev) => ({ ...prev, ssh_passphrase: e.target.value }))}
              placeholder="Необязательно"
              disabled={sshSubmitting}
            />
          </div>

          <div className="grid gap-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Label htmlFor="ssh-host-key-fingerprint">Отпечаток SSH-сервера (SHA256)</Label>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleDiscoverDialogSsh()}
                disabled={sshSubmitting || discoverSshLoading}
              >
                {discoverSshLoading ? <Loader2 size={14} className="animate-spin" /> : null}
                Получить отпечаток
              </Button>
            </div>
            {sshDialogNode?.ssh_host_key_fingerprint ? (
              <p className="text-xs text-muted-foreground">
                Закреплённый отпечаток: <span className="font-mono">{sshDialogNode.ssh_host_key_fingerprint}</span>
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                Отпечаток ещё не подтверждён — панель не подключится к узлу, пока вы не подтвердите отпечаток сервера.
              </p>
            )}
            <Input
              id="ssh-host-key-fingerprint"
              value={sshForm.ssh_host_key_fingerprint}
              onChange={(e) => setSshForm((prev) => ({ ...prev, ssh_host_key_fingerprint: e.target.value }))}
              placeholder="SHA256:…"
              className="font-mono text-xs"
              disabled={sshSubmitting}
            />
            <p className="text-xs text-muted-foreground">
              Сверьте с сервером: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub. Если хост и порт не меняются, поле
              можно оставить пустым.
            </p>
            {sshHostKeyNotice && (
              <SettingsAlert variant="warning" title="Подтвердите отпечаток SSH-сервера">
                {sshHostKeyNotice}
              </SettingsAlert>
            )}
          </div>
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={!!confirmAction}
        onOpenChange={(open) => {
          if (!open && !confirmLoading) closeConfirm()
        }}
        title={
          confirmAction === 'delete'
            ? 'Удалить узел?'
            : confirmAction === 'rotate-key'
              ? 'Ротация API-ключа?'
              : confirmAction === 'enable-mtls'
                ? confirmTarget && isProxyNode(confirmTarget)
                  ? 'Отметить mTLS?'
                  : 'Включить mTLS?'
                : confirmAction === 'switch-http'
                  ? confirmTarget && nodeTransportId(confirmTarget) === 'ssh'
                    ? 'Переключить на HTTP?'
                    : 'Вернуть узел на HTTP?'
                  : confirmAction === 'restart-agent'
                    ? 'Перезапустить node agent?'
                    : confirmAction === 'make-default'
                      ? 'Сделать узел основным для пользователей?'
                      : ''
        }
        description={
          confirmTarget ? (
            <>
              Узел: <strong>{confirmTarget.name}</strong>
              {confirmAction === 'delete' ? `, клиентов: ${confirmTarget.client_count ?? 0}` : null}
            </>
          ) : undefined
        }
        confirmPhrase={confirmAction === 'delete' && confirmTarget?.client_count ? confirmTarget.name : undefined}
        confirmPhraseLabel="Введите имя узла, чтобы подтвердить удаление"
        alert={
          confirmAction === 'delete'
            ? {
                variant: 'danger',
                title: 'Необратимое действие',
                children: <NodeDeletionNotes />,
              }
            : confirmAction === 'rotate-key'
              ? {
                  variant: 'warning',
                  title: 'Старый ключ перестанет работать',
                  children:
                    'Панель передаст агенту новый API-ключ: агент сразу перейдёт на него и сохранит в backend/node_agent.env (права 600), на сервере ничего править не нужно. Узел должен быть на связи. Сначала обновите агент до 1.11.0: агент 1.8.0 может потерять новый ключ при перезапуске.',
                }
              : confirmAction === 'enable-mtls'
                ? confirmTarget && isProxyNode(confirmTarget)
                  ? {
                      variant: 'info',
                      title: 'Только флаг в панели',
                      children: (
                        <>
                          Панель начнёт ходить к proxy_agent по HTTPS. Сертификаты на RU-прокси ставятся вручную —
                          панель их не provision’ит.{' '}
                          <a
                            href={DOCS.proxyAgent}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-medium underline underline-offset-2"
                          >
                            Инструкция proxy_agent
                          </a>
                          .
                        </>
                      ),
                    }
                  : {
                      variant: 'warning',
                      title: 'Перезапуск node agent',
                      children:
                        'Будет сгенерирован сертификат, node agent перезапустится ~5–30 сек. Связь может кратковременно прерваться.',
                    }
                : confirmAction === 'switch-http'
                  ? confirmTarget && nodeTransportId(confirmTarget) === 'ssh'
                    ? {
                        variant: 'info',
                        title: 'SSH-туннель будет закрыт',
                        children:
                          'Панель начнёт ходить к агенту напрямую по host:port узла. Агент должен слушать публичный адрес.',
                      }
                    : plainHttpNotice
                      ? { variant: 'danger', title: 'Ключ узла уйдёт без шифрования', children: plainHttpNotice }
                      : confirmTarget && isProxyNode(confirmTarget)
                        ? {
                            variant: 'warning',
                            title: 'Только флаг в панели',
                            children:
                              'Сбрасывается флаг mTLS в базе панели. proxy_agent может продолжать работать с mTLS — для полного отключения настройте узел вручную.',
                          }
                        : {
                            variant: 'warning',
                            title: 'Связь станет незашифрованной',
                            children:
                              'Панель выключит mTLS на узле, агент перезапустится (5–30 секунд). Чтобы выдать сертификаты заново, после этого снова включите HTTPS + mTLS.',
                          }
                  : confirmAction === 'restart-agent'
                    ? {
                        variant: 'warning',
                        title: 'Кратковременный разрыв связи',
                        children:
                          'Node agent перезапустится через несколько секунд (~5–30 сек). VPN-службы на узле не затрагиваются.',
                      }
                    : confirmAction === 'make-default'
                      ? {
                          variant: 'warning',
                          title: confirmTarget?.status === 'offline' ? 'Узел сейчас не в сети' : 'Изменится у всех',
                          children:
                            'Пользователи будут создавать новые конфиги на этом узле. На него же перейдут Telegram-бот, Mini App и публичные ссылки на маршруты. Уже выданные конфиги останутся на своих узлах, у администраторов открытый узел не изменится.',
                        }
                      : undefined
        }
        confirmLabel={
          confirmAction === 'delete'
            ? 'Удалить'
            : confirmAction === 'rotate-key'
              ? 'Сгенерировать ключ'
              : confirmAction === 'enable-mtls'
                ? confirmTarget && isProxyNode(confirmTarget)
                  ? 'Отметить mTLS'
                  : 'Включить mTLS'
                : confirmAction === 'switch-http'
                  ? confirmTarget && nodeTransportId(confirmTarget) === 'ssh'
                    ? 'Переключить на HTTP'
                    : plainHttpNotice
                      ? 'Всё равно вернуть HTTP'
                      : 'Вернуть HTTP'
                  : confirmAction === 'restart-agent'
                    ? 'Перезапустить'
                    : confirmAction === 'make-default'
                      ? 'Сделать основным для пользователей'
                      : 'Подтвердить'
        }
        destructive={confirmAction === 'delete'}
        loading={confirmLoading}
        onConfirm={handleConfirm}
      />

      <ConfirmDialog
        open={!!bulkConfirmAction}
        onOpenChange={(open) => {
          if (!open && !confirmLoading) closeBulkConfirm()
        }}
        title={
          bulkConfirmAction === 'delete'
            ? `Удалить ${bulkDeleteTargets.length} ${pluralRu(bulkDeleteTargets.length, ['узел', 'узла', 'узлов'])}?`
            : bulkConfirmAction === 'enable-mtls'
              ? `Включить mTLS на ${mtlsSwitchCandidates(getSelectedNodes(filteredNodes, visibleSelectedIds)).length} узл(ах)?`
              : bulkConfirmAction === 'update-agents'
                ? 'Обновить агентов по очереди?'
                : ''
        }
        description={
          bulkConfirmAction === 'delete' ? (
            <>{bulkDeleteTargets.map((node) => `${node.name} (клиентов: ${node.client_count ?? 0})`).join(', ')}</>
          ) : bulkConfirmAction === 'update-agents' ? (
            <>
              Узлы:{' '}
              <strong>
                {rollingUpdateCandidates(getSelectedNodes(filteredNodes, visibleSelectedIds))
                  .map((node) => node.name)
                  .join(', ')}
              </strong>
              . Агент на каждом узле обновится и перезапустится, VPN-службы не затрагиваются.
            </>
          ) : bulkConfirmAction === 'enable-mtls' ? (
            <>Node agent на каждом узле будет перезапущен (~5–30 сек). Связь может кратковременно прерваться.</>
          ) : undefined
        }
        alert={
          bulkConfirmAction === 'delete'
            ? {
                variant: 'danger',
                title: 'Необратимое действие',
                children: <NodeDeletionNotes />,
              }
            : bulkConfirmAction === 'enable-mtls'
              ? {
                  variant: 'warning',
                  title: 'Перезапуск node agent',
                  children: 'Операция выполняется последовательно для каждого выбранного узла без mTLS.',
                }
              : undefined
        }
        confirmPhrase={
          bulkConfirmAction === 'delete' && bulkDeleteTargets.some((node) => node.client_count) ? 'УДАЛИТЬ' : undefined
        }
        confirmLabel={
          bulkConfirmAction === 'delete'
            ? 'Удалить выбранные'
            : bulkConfirmAction === 'enable-mtls'
              ? 'Включить mTLS'
              : bulkConfirmAction === 'update-agents'
                ? 'Обновить'
                : 'Подтвердить'
        }
        destructive={bulkConfirmAction === 'delete'}
        loading={confirmLoading}
        onConfirm={handleBulkConfirm}
      />

      <ConfirmDialog
        open={haDeleteBlockedNodes.length > 0}
        onOpenChange={(open) => {
          if (!open) setHaDeleteBlockedNodes([])
        }}
        title={haDeleteBlockedNodes.length === 1 ? 'Невозможно удалить узел' : 'Невозможно удалить выбранные узлы'}
        description={
          haDeleteBlockedNodes.length === 1 ? (
            <>
              Узел: <strong>{haDeleteBlockedNodes[0]?.name}</strong>
            </>
          ) : (
            <>Узлов в HA-группе: {haDeleteBlockedNodes.length}</>
          )
        }
        alert={{
          variant: 'warning',
          title: 'Узел в группе синхронизации',
          children: (
            <div className="space-y-3 text-sm leading-relaxed">
              <ul className="list-disc space-y-1 pl-4">
                {haDeleteBlockedNodes.map((node) => {
                  const membership = findNodeHaMembership(node.id, syncGroups)
                  return (
                    <li key={node.id}>
                      <strong>{node.name}</strong>
                      {membership ? ` — группа «${membership.groupName}»` : null}
                    </li>
                  )
                })}
              </ul>
              <p>{nodeHaDeleteBlockedHint()}</p>
            </div>
          ),
        }}
        confirmHidden
        onConfirm={() => setHaDeleteBlockedNodes([])}
      />

      <NodeUpdateDialog
        node={updateNodeTarget}
        open={!!updateNodeTarget}
        onOpenChange={(open) => {
          if (!open) setUpdateNodeTarget(null)
        }}
        onComplete={async () => {
          await reloadNodes()
        }}
      />
    </div>
  )
}
