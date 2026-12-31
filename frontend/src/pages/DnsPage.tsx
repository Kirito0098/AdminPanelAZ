import { useState } from 'react'
import { Navigate } from 'react-router-dom'
import { Globe } from 'lucide-react'
import { useAuth } from '@/context/AuthContext'
import { useNode } from '@/context/NodeContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useUnsavedGuard } from '@/hooks/useUnsavedGuard'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import DnsServersCard, { type DnsChoice } from '@/components/protocols/openvpn/DnsServersCard'
import DnsAaaaCard from '@/components/protocols/openvpn/DnsAaaaCard'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import './DnsPage.css'

export default function DnsPage() {
  const { user } = useAuth()
  const { activeNode, loading } = useNode()
  const readonly = useHaReplicaReadonly()
  const [drafts, setDrafts] = useState<Record<number, DnsChoice>>({})
  const [savingFor, setSavingFor] = useState<number | null>(null)
  useUnsavedGuard(Object.keys(drafts).length > 0)

  if (user?.role !== 'admin') return <Navigate to="/" replace />
  if (loading || !activeNode || activeNode.node_kind === 'proxy')
    return (
      <PageSectionHeader
        icon={Globe}
        title="DNS"
        docsHref={DOCS.antizapretConfig}
        description={loading ? 'Загрузка узла…' : 'Выберите VPN-узел для настройки DNS.'}
      />
    )

  const { id, name } = activeNode
  const otherDraft = Object.keys(drafts).some((key) => Number(key) !== id)
  const busy = savingFor !== null
  return (
    <div className="dn-page">
      <HaReplicaBanner />
      <DnsServersCard
        key={`${id}-${readonly}`}
        activeNodeId={id}
        nodeName={name}
        disabled={readonly}
        aaaaSaving={busy}
        initialDraft={drafts[id]}
        onDraftChange={(draft) =>
          setDrafts((current) => {
            const next = { ...current }
            if (draft) next[id] = draft
            else delete next[id]
            return next
          })
        }
        pendingElsewhere={otherDraft}
      >
        {(pending, refreshKey) => (
          <DnsAaaaCard
            activeNodeId={id}
            nodeName={name}
            disabled={readonly || pending || busy}
            refreshKey={refreshKey}
            pendingChanges={pending}
            onSavingChange={(saving) => setSavingFor(saving ? id : null)}
          />
        )}
      </DnsServersCard>
    </div>
  )
}
