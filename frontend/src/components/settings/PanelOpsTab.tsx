import './RelayOperations.css'
import PanelRebuildCard from '@/components/settings/PanelRebuildCard'
import PanelRestartCard from '@/components/settings/PanelRestartCard'

export default function PanelOpsTab() {
  return (
    <div className="ro-ops ro-commands">
      <PanelRebuildCard />
      <PanelRestartCard />
    </div>
  )
}
