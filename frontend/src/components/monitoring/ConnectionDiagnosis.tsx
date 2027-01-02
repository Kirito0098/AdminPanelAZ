import { useEffect, useState } from 'react'
import { Activity } from 'lucide-react'
import { getClientPolicies, getConfigs } from '@/api/client'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { DiagnosisPanel } from '@/components/dashboard/ClientDiagnosis'
import { useNode } from '@/context/NodeContext'
import { getPolicyForConfig } from '@/lib/configCardUtils'
import type { VpnConfig, ClientAccessPolicy } from '@/types'

interface Props {
  name: string
  nodeId?: number | null
  protocol: 'openvpn' | 'wireguard' | 'amneziawg2'
}

function CheckConnection({ name, nodeId, protocol, close }: Props & { close: () => void }) {
  const { activeNode, activate, nodes } = useNode()
  const [data, setData] = useState<{config: VpnConfig; policy?: ClientAccessPolicy}>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [target] = useState(nodeId ?? activeNode?.id)
  const current = target != null && target === activeNode?.id
  const node = nodes.find(n => n.id === target)

  useEffect(() => {
    if (!current) return
    let valid = true
    setError('')
    setData(undefined)
    void Promise.all([getConfigs(), getClientPolicies([name]).catch(() => ({}))])
      .then(([configs, policies]) => {
        if (!valid) return
        const config = configs.find(c => c.client_name === name && c.vpn_type === protocol && c.on_active_node !== false)
        if (!config) setError('На выбранном узле нет этой конфигурации в панели.')
        else setData({ config, policy: getPolicyForConfig(config, policies) })
      })
      .catch(() => { if (valid) setError('Не удалось получить данные клиента.') })
    return () => { valid = false }
  }, [name, current, protocol])

  if (data && current) return <DiagnosisPanel {...data} tab={protocol} close={close}/>
  return <>
    <SheetTitle>Диагностика клиента</SheetTitle>
    <h3>{name}</h3>
    <SheetDescription>
      {error || (current ? 'Проверка…' : node ? 'Для диагностики выберите узел подключения.' : 'Узел недоступен.')}
    </SheetDescription>
    {!current && node && <button className="mt-4 rounded-lg border p-2" disabled={busy} onClick={() => {
      setBusy(true)
      void activate(node.id).catch(() => setError('Не удалось выбрать узел.')).finally(() => setBusy(false))
    }}>Выбрать узел «{node.name}»</button>}
  </>
}

export default function ConnectionDiagnosis(props: Props) {
  const [open, setOpen] = useState(false)
  const label = 'Диагностика · ' + props.name
  return <Sheet open={open} onOpenChange={setOpen}>
    <button className="care-trigger" aria-haspopup="dialog" aria-label={label} title={label}
      onClick={event => { event.stopPropagation(); setOpen(true) }}><Activity size={16}/></button>
    {open && <SheetContent side="right" className="care-panel">
      <CheckConnection {...props} close={() => setOpen(false)} />
    </SheetContent>}
  </Sheet>
}
