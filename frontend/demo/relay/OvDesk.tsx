import {Link as OvLink} from 'react-router-dom'
import {useNode as useOvNode} from '@/context/NodeContext'
import {useUnsavedGuard as useOvGuard} from '@/hooks/useUnsavedGuard'
import {DOCS as ovDocs} from '@/lib/docsUrls'
import {Globe as OvGlobe, BookOpen, Network as OvNetwork, FileText as OvFile, ShieldCheck as OvShield, SlidersHorizontal as OvSliders, Server as OvServer, Layers as OvLayers} from 'lucide-react'
import OvGuard from 'relay-ov-guard'

export default function OpenVpnPanelTab({activeNodeId,nodeName,disabled,onDirtyChange}){
 const {activeNodeHa:ha,activeNode,syncGroups}=useOvNode()
 const [tab,setTab]=useState(0)
 const [remote,setRemote]=useState(false)
 const [changes,setChanges]=useState([false,false])
 const group=syncGroups.find(g=>g.primary_node_id===activeNodeId)
 const [memberId,setMember]=useState(activeNodeId)
 const member=group?.members?.find(m=>m.node_id===memberId)
 const [guard,setGuard]=useState(false)
 const dirty=[remote,...changes,guard]
 useOvGuard(dirty.some(Boolean))
 const sections=[['Подключение',OvNetwork],['Профили и логи',OvFile],['Сервер',OvSliders],['Buffer Guard',OvShield]]
 if(!activeNodeId||activeNode?.node_kind==='proxy')return <p>Выберите VPN-узел для управления OpenVPN.</p>
 return <div className="ov-page">
  <div className="az-head"><div><h1>OpenVPN</h1><p className="ov-intro">Настройки MTU, DCO и журналов без переустановки AntiZapret-VPN.</p>
   <div className="az-summary">{ha&&<span>HA-группа «{ha.group_name}»</span>}<span className="ov-node"><OvServer size={14}/>{ha?(ha.role==='primary'?'Основной · ':'Реплика · '):''}{nodeName}</span></div>
  </div><div className="az-tools"><OvLink to="/dns"><OvGlobe size={15}/>DNS</OvLink><a href={ovDocs.antizapretConfig} target="_blank" rel="noreferrer"><BookOpen size={15}/>Инструкция</a></div></div>
  <div className="az-bar"><div className="az-nav">{sections.map(([name,Icon],i)=><button type="button" aria-pressed={tab===i} key={name} onClick={()=>setTab(i)}><Icon size={15}/>{name}{dirty[i]&&<span> •</span>}</button>)}</div></div>
  <div hidden={tab!==0}><div className="ov-grid ov-connect">
   <section className="ov-card"><header><OvNetwork/><div><h2>Адреса подключения</h2><p>Клиент пробует адреса сверху вниз. До 8 адресов в профиле .ovpn.</p></div></header>
   <div className="ov-remote"><RemoteHostsCard nodeId={activeNodeId} disabled={disabled} variant="embedded" onDirtyChange={setRemote}/></div>
   </section>
   <div className="ov-stack">
    <section className="ov-card"><header><OvLayers/><h2>Multihome</h2></header>
     <div className="ov-pad"><OpenVpnMultihomeToggle nodeId={activeNodeId} disabled={disabled}/></div>
    </section>
    <section className="ov-card"><header><OvFile/><h2>Что изменится у клиентов</h2></header>
     <div className="ov-help"><p>Первый адрес станет точкой входа. Остальные останутся запасными для OpenVPN.</p><p>Чтобы получить новый список, клиенту нужно скачать и импортировать профиль заново.</p>
     <OvLink to="/protocols/antizapret">Адреса в AntiZapret →</OvLink></div>
    </section>
   </div>
  </div></div>
  <div hidden={tab!==1&&tab!==2}><OpenVpnTuningCard activeNodeId={activeNodeId} nodeName={nodeName} disabled={disabled} tab={tab} onChange={setChanges}/></div>
  <div hidden={tab!==3}><OvGuard key={member?.node_id||activeNodeId} id={member?.node_id||activeNodeId} name={member?.node_name||nodeName} onChange={setGuard} members={group?.members} selectNode={setMember}/></div>
 </div>
}

