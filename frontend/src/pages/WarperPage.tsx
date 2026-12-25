import { useCallback, useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { Activity, Globe, Library, Network, Settings2 } from 'lucide-react'
import { getWarperDomains, getWarperHealth, getWarperStatus, getWarperTraffic } from '@/api/client'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import SettingsAlert from '@/components/settings/SettingsAlert'
import CatalogTab from '@/components/warper/CatalogTab'
import DomainsTab from '@/components/warper/DomainsTab'
import IpRangesTab from '@/components/warper/IpRangesTab'
import MonitoringTab from '@/components/warper/MonitoringTab'
import OverviewCards from '@/components/warper/OverviewCards'
import SettingsTab from '@/components/warper/SettingsTab'
import WarperAlerts from '@/components/warper/WarperAlerts'
import WarperHero from '@/components/warper/WarperHero'
import WarperInstallPrompt from '@/components/warper/WarperInstallPrompt'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/context/AuthContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import type { WarperDomainsResponse, WarperHealthResponse, WarperStatusResponse } from '@/types'
import { countWarperUserDomains, formatNodeLabel, type WarperTab } from '@/components/warper/utils'

export default function WarperPage() {
  const { activeNode, loading: nodeLoading } = useNode()
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const haReplicaReadonly = useHaReplicaReadonly()
  const [tab, setTab] = useState<WarperTab>('domains')
  // Вкладки с формами остаются смонтированными после первого открытия: иначе набранное теряется.
  const [visited, setVisited] = useState<ReadonlySet<WarperTab>>(new Set<WarperTab>(['domains']))
  const openTab = (next: WarperTab) => {
    setTab(next)
    setVisited((prev) => new Set(prev).add(next))
  }
  const keepMounted = (value: WarperTab) => (visited.has(value) ? true : undefined)
  const [health, setHealth] = useState<WarperHealthResponse | null>(null)
  const [status, setStatus] = useState<WarperStatusResponse | null>(null)
  const [domainsPayload, setDomainsPayload] = useState<WarperDomainsResponse | null>(null)
  const [domainCount, setDomainCount] = useState<number | null>(null)
  const [trafficToday, setTrafficToday] = useState<Record<string, unknown> | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [partialLoadError, setPartialLoadError] = useState<string | null>(null)

  const activeNodeId = activeNode?.id ?? null
  const [loadedNodeId, setLoadedNodeId] = useState<number | null | undefined>(undefined)
  const requests = useLatestRequest(activeNodeId)

  const load = useCallback(async () => {
    if (!isAdmin) return
    setLoading(true)
    setLoadError(null)
    setPartialLoadError(null)
    await runLatest(
      requests,
      async () => {
        const healthData = await getWarperHealth()
        if (!healthData.installed) {
          return {
            healthData,
            statusData: null,
            domainsData: null,
            trafficData: null,
            partialError: null,
          }
        }
        const [statusResult, domainsResult, trafficResult] = await Promise.allSettled([
          getWarperStatus(),
          getWarperDomains(),
          getWarperTraffic('today'),
        ])
        const errors: string[] = []
        const collectError = (label: string, result: PromiseSettledResult<unknown>) => {
          if (result.status !== 'rejected') return
          const reason = result.reason
          const message =
            reason instanceof Error
              ? reason.message
              : typeof reason === 'string'
                ? reason
                : 'неизвестная ошибка'
          errors.push(`${label}: ${message}`)
        }
        collectError('Статус', statusResult)
        collectError('Домены', domainsResult)
        collectError('Трафик', trafficResult)
        return {
          healthData,
          statusData: statusResult.status === 'fulfilled' ? statusResult.value : null,
          domainsData: domainsResult.status === 'fulfilled' ? domainsResult.value : null,
          trafficData: trafficResult.status === 'fulfilled' ? trafficResult.value : null,
          partialError: errors.length > 0 ? errors.join('; ') : null,
        }
      },
      {
        apply: ({ healthData, statusData, domainsData, trafficData, partialError }) => {
          setLoadedNodeId(activeNodeId)
          setHealth(healthData)
          setStatus(statusData)
          setDomainsPayload(domainsData)
          setDomainCount(domainsData ? countWarperUserDomains(domainsData) : null)
          setTrafficToday(trafficData?.data ?? null)
          setPartialLoadError(partialError)
        },
        fail: (err) => {
          setLoadedNodeId(activeNodeId)
          setHealth(null)
          setStatus(null)
          setDomainsPayload(null)
          setDomainCount(null)
          setTrafficToday(null)
          setPartialLoadError(null)
          setLoadError(err instanceof Error ? err.message : 'Не удалось загрузить AZ-WARP')
        },
        settle: () => setLoading(false),
      },
    )
  }, [activeNodeId, isAdmin, requests])

  useEffect(() => {
    if (nodeLoading || !isAdmin) return
    void load()
  }, [load, nodeLoading, isAdmin])

  if (!isAdmin) return <Navigate to="/" replace />

  const nodeLabel = formatNodeLabel(health, activeNode)
  const warperReady = Boolean(health?.installed)

  return (
    <div className="space-y-5">
      <HaReplicaBanner />
      <WarperHero
        health={health}
        loading={loading}
        nodeLabel={nodeLabel}
        readonly={haReplicaReadonly}
        onRefresh={() => void load()}
        onToggled={() => void load()}
      />

      <WarperAlerts
        health={health}
        activeNode={activeNode}
        loadError={loadError}
        readonly={haReplicaReadonly}
        onToggled={() => void load()}
      />

      {partialLoadError && (
        <SettingsAlert variant="warning" title="Не удалось загрузить часть данных AZ-WARP">
          <p>{partialLoadError}</p>
          <div className="mt-3">
            <Button type="button" variant="secondary" size="sm" onClick={() => void load()}>
              Повторить
            </Button>
          </div>
        </SettingsAlert>
      )}

      {warperReady && (
        <OverviewCards
          health={health}
          status={status}
          domainCount={domainCount}
          trafficToday={trafficToday}
          loading={loading}
          onNavigate={openTab}
        />
      )}

      {warperReady ? (
      <Tabs value={tab} onValueChange={(v) => openTab(v as WarperTab)} className="space-y-4">
        <TabsList className="flex h-auto w-full flex-wrap gap-1 bg-muted/50 p-1 sm:inline-flex sm:w-auto">
          <TabsTrigger value="domains" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Globe className="h-4 w-4" />
            <span>Домены</span>
          </TabsTrigger>
          <TabsTrigger value="catalog" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Library className="h-4 w-4" />
            <span>Каталог</span>
          </TabsTrigger>
          <TabsTrigger value="ip-ranges" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Network className="h-4 w-4" />
            <span className="sm:hidden">Подсети</span>
            <span className="hidden sm:inline">IP-подсети</span>
          </TabsTrigger>
          <TabsTrigger value="monitoring" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Activity className="h-4 w-4" />
            <span className="sm:hidden">Монит.</span>
            <span className="hidden sm:inline">Мониторинг</span>
          </TabsTrigger>
          <TabsTrigger value="settings" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Settings2 className="h-4 w-4" />
            <span className="sm:hidden">Настр.</span>
            <span className="hidden sm:inline">Настройки</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent
          value="domains"
          forceMount={keepMounted('domains')}
          className="mt-0 focus-visible:outline-none data-[state=inactive]:hidden"
        >
          <DomainsTab
            health={health}
            initialDomains={loadedNodeId === activeNodeId ? domainsPayload : undefined}
            readonly={haReplicaReadonly}
            onDomainsChange={setDomainCount}
            onDomainsPayload={setDomainsPayload}
          />
        </TabsContent>

        <TabsContent value="catalog" className="mt-0 focus-visible:outline-none">
          <CatalogTab health={health} readonly={haReplicaReadonly} onDomainsChange={() => void load()} />
        </TabsContent>

        <TabsContent
          value="ip-ranges"
          forceMount={keepMounted('ip-ranges')}
          className="mt-0 focus-visible:outline-none data-[state=inactive]:hidden"
        >
          <IpRangesTab health={health} readonly={haReplicaReadonly} />
        </TabsContent>

        <TabsContent value="monitoring" className="mt-0 focus-visible:outline-none">
          <MonitoringTab
            health={health}
            status={status}
            loadError={loadError}
            activeNode={activeNode}
          />
        </TabsContent>

        <TabsContent
          value="settings"
          forceMount={keepMounted('settings')}
          className="mt-0 focus-visible:outline-none data-[state=inactive]:hidden"
        >
          <SettingsTab health={health} readonly={haReplicaReadonly} onUpdated={() => void load()} />
        </TabsContent>
      </Tabs>
      ) : !loading ? (
        health ? (
          <WarperInstallPrompt health={health} activeNode={activeNode} />
        ) : (
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            Повторить
          </Button>
        )
      ) : null}
    </div>
  )
}
