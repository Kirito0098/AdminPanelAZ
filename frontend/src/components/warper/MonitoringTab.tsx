import { HealthChecks } from './WarpChecks'
import { useState } from 'react'
import { Activity, FileText, Stethoscope } from 'lucide-react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import type { Node, WarperHealthResponse, WarperStatusResponse } from '@/types'
import DoctorSection from './DoctorSection'
import LogsTab from './LogsTab'
import StatusSection from './StatusSection'
import TrafficTab from './TrafficTab'
import WarperSection from './WarperSection'

interface MonitoringTabProps {
  health: WarperHealthResponse | null
  status: WarperStatusResponse | null
  loadError: string | null
  onUpdated?: () => void
  activeNode: Node | null
}

type MonitorView = 'overview' | 'logs' | 'doctor'

export default function MonitoringTab({ health, status, loadError, activeNode, onUpdated }: MonitoringTabProps) {
  const [view, setView] = useState<MonitorView>('overview')

  return (
    <div className="space-y-4">
      {loadError && (
        <p className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
          {loadError}
        </p>
      )}

      <Tabs value={view} onValueChange={(value) => setView(value as MonitorView)} className="space-y-4">
        <TabsList className="wp-subnav">
          <TabsTrigger value="overview" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Activity className="h-4 w-4" />
            Обзор
          </TabsTrigger>
          <TabsTrigger value="logs" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <FileText className="h-4 w-4" />
            Логи
          </TabsTrigger>
          <TabsTrigger value="doctor" className="shrink-0 snap-start gap-1.5 data-[state=active]:shadow-sm">
            <Stethoscope className="h-4 w-4" />
            <span className="sm:hidden">Доктор</span>
            <span className="hidden sm:inline">Диагностика</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="mt-0 space-y-4 focus-visible:outline-none">
          <WarperSection
            title="Состояние узла"
            icon={Activity}
            description="Состояние sing-box, kresd и статистика WARP"
          >
            <StatusSection health={health} status={status} activeNode={activeNode} />
            <HealthChecks status={status} health={health} onUpdated={onUpdated} />
          </WarperSection>
          <WarperSection title="Трафик WARP" icon={Activity}>
            <TrafficTab health={health} />
          </WarperSection>
        </TabsContent>

        <TabsContent value="logs" className="mt-0 focus-visible:outline-none">
          <WarperSection
            title="Логи sing-box"
            icon={FileText}
            description="Последние строки журнала с фильтром по тексту"
          >
            <LogsTab health={health} />
          </WarperSection>
        </TabsContent>

        <TabsContent value="doctor" className="mt-0 focus-visible:outline-none">
          <WarperSection
            title="Диагностика AZ-WARP"
            icon={Stethoscope}
            description="Проверка sing-box, kresd и конфигурации"
          >
            <DoctorSection key={activeNode?.id} health={health} activeNode={activeNode} />
          </WarperSection>
        </TabsContent>
      </Tabs>
    </div>
  )
}
