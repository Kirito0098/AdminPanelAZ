import './Awg2Page.css'
import { LayoutDashboard, Download, Eye, Route, Shield } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { ApiError, getAwg2Health, getAwg2Status } from '@/api/client'
import Awg2Hero from '@/components/awg2/Awg2Hero'
import Awg2OverviewCards from '@/components/awg2/Awg2OverviewCards'
import BackupTab from '@/components/awg2/BackupTab'
import Awg2Guide from '@/components/awg2/Awg2HelpStub'
import Awg2InstallPrompt from '@/components/awg2/Awg2InstallPrompt'
import ObfuscationTab from '@/components/awg2/ObfuscationTab'
import RoutesTab from '@/components/awg2/RoutesTab'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import { formatAwg2NodeLabel, type Awg2Tab } from '@/components/awg2/utils'
import ServiceFailureAlert from '@/components/shared/ServiceFailureAlert'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useAuth } from '@/context/AuthContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { protocolLabel } from '@/lib/vpnTypes'
import type { Awg2HealthResponse, Awg2StatusResponse } from '@/types'

export default function Awg2Page() {
  const { activeNode, loading: nodeLoading } = useNode()
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const haReplicaReadonly = useHaReplicaReadonly()
  const activeNodeId = activeNode?.id ?? null
  // Ответы запросов, начатых для прежнего активного узла, к новому не применяются.
  const requests = useLatestRequest(activeNodeId)
  const [tab, setTab] = useState<Awg2Tab | 'overview'>('overview')
  const [health, setHealth] = useState<Awg2HealthResponse | null>(null)
  const [status, setStatus] = useState<Awg2StatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!isAdmin) return
    const isCurrent = requests.begin()
    setLoading(true)
    setLoadError(null)
    setStatusError(null)
    try {
      const healthData = await getAwg2Health()
      if (!isCurrent()) return
      setHealth(healthData)
      if (!healthData.installed) {
        setStatus(null)
        return
      }
      try {
        const statusData = await getAwg2Status()
        if (isCurrent()) setStatus(statusData)
      } catch (err) {
        if (!isCurrent()) return
        if (err instanceof ApiError && err.status === 409) {
          const freshHealth = await getAwg2Health().catch(() => null)
          if (!isCurrent()) return
          if (freshHealth) setHealth(freshHealth)
          setStatus(null)
          if (!freshHealth || freshHealth.installed) {
            setStatusError(err.message || 'Не удалось получить статус слоя')
          }
        } else {
          setStatus(null)
          setStatusError(err instanceof Error && err.message ? err.message : 'Не удалось получить статус слоя')
        }
      }
    } catch (err) {
      if (!isCurrent()) return
      setHealth(null)
      setStatus(null)
      setLoadError(err instanceof Error ? err.message : `Не удалось загрузить данные ${protocolLabel('amneziawg2')}`)
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [isAdmin, requests])

  useEffect(() => {
    if (nodeLoading || !isAdmin) return
    void load()
  }, [load, nodeLoading, activeNodeId, isAdmin])

  const stateNodeIdRef = useRef(activeNodeId)
  // Смена активного узла: состояние прежнего узла к новому не относится до прихода ответа.
  useEffect(() => {
    if (stateNodeIdRef.current === activeNodeId) return
    stateNodeIdRef.current = activeNodeId
    setHealth(null)
    setStatus(null)
    setLoadError(null)
    setStatusError(null)
    setLoading(true)
  }, [activeNodeId])

  if (!isAdmin) return <Navigate to="/" replace />

  const failure = status?.expiry_failure
  const nodeLabel = formatAwg2NodeLabel(health, activeNode)
  const ready = Boolean(health?.installed)

  return (
    <div className="aw-page space-y-4">
      <HaReplicaBanner />
      <Awg2Hero
        health={health}
        loading={loading}
        nodeLabel={nodeLabel}
        readonly={haReplicaReadonly}
        onRefresh={() => void load()}
        onUpdated={() => void load()}
      />

      {loadError && (
        <SettingsAlert variant="danger" title="Ошибка загрузки">
          {loadError}
        </SettingsAlert>
      )}

      {statusError && (
        <SettingsAlert variant="warning" title="Не удалось получить статус слоя">
          {statusError}
        </SettingsAlert>
      )}

      {ready && failure && (
        <ServiceFailureAlert
          title="Не удалось завершить очистку просроченных клиентов"
          unit="awg-expire.service"
          failure={failure}
        >
          {failure.missing_profile
            ? `В расписании есть клиент «${failure.missing_profile}» (${failure.tunnel === 'vpn' ? 'Полный VPN' : 'AntiZapret'}), но файл профиля отсутствует. Проверьте запись в expiry.tsv на узле.`
            : 'Проверьте журнал службы на узле. У части клиентов доступ мог сохраниться после окончания срока.'}
        </ServiceFailureAlert>
      )}

      {ready ? (
        <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="space-y-4">
          <TabsList className="aw-tabs">
            <TabsTrigger value="overview">
              <LayoutDashboard size={15} />
              Обзор
            </TabsTrigger>
            <TabsTrigger value="obfuscation" className="gap-1.5">
              <Eye className="h-4 w-4" />
              Обфускация
            </TabsTrigger>
            <TabsTrigger value="backup" className="gap-1.5">
              <Download className="h-4 w-4" />
              Резервная копия
            </TabsTrigger>
            <TabsTrigger value="routes" className="gap-1.5">
              <Route className="h-4 w-4" />
              Маршруты
            </TabsTrigger>
            <TabsTrigger value="help" className="gap-1.5">
              <Shield className="h-4 w-4" />
              Справка
            </TabsTrigger>
          </TabsList>

          <TabsContent value="overview">
            <Awg2OverviewCards
              key={activeNodeId}
              goRoutes={() => setTab('routes')}
              health={health}
              status={status}
              loading={loading}
            />
          </TabsContent>
          <TabsContent value="obfuscation" className="mt-0 focus-visible:outline-none">
            <ObfuscationTab key={activeNodeId} health={health} />
          </TabsContent>

          <TabsContent value="backup" className="mt-0 focus-visible:outline-none">
            <BackupTab key={activeNodeId} health={health} />
          </TabsContent>

          <TabsContent value="routes" className="mt-0 focus-visible:outline-none">
            <RoutesTab key={activeNodeId ?? 'none'} health={health} readonly={haReplicaReadonly} />
          </TabsContent>

          <TabsContent value="help" className="mt-0 focus-visible:outline-none">
            <Awg2Guide health={health} go={setTab} />
          </TabsContent>
        </Tabs>
      ) : !loading && !loadError ? (
        <Awg2InstallPrompt
          health={health}
          activeNode={activeNode}
          readonly={haReplicaReadonly}
          onInstalled={() => void load()}
        />
      ) : null}
    </div>
  )
}
