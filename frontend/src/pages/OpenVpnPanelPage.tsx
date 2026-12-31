import { Navigate } from 'react-router-dom'
import '@/components/protocols/openvpn/openvpn.css'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import OpenVpnPanelTab from '@/components/protocols/openvpn/OpenVpnPanelTab'
import { useAuth } from '@/context/AuthContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
export default function OpenVpnPanelPage() {
  const { user } = useAuth()
  const { activeNode } = useNode()
  const haReplicaReadonly = useHaReplicaReadonly()
  if (user?.role !== 'admin') {
    return <Navigate to="/routing" replace />
  }

  return (
    <div className="space-y-6">
      <HaReplicaBanner />
      <OpenVpnPanelTab
        key={activeNode?.id}
        activeNodeId={activeNode?.id ?? null}
        nodeName={activeNode?.name ?? null}
        disabled={haReplicaReadonly}
      />
    </div>
  )
}
