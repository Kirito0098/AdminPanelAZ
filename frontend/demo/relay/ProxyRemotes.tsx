import {useEffect,useState} from 'react'
import {ArrowUp,ArrowDown,X,Plus,Shield,Waypoints,Save} from 'lucide-react'
import {getNodeRemoteHosts,putNodeRemoteHosts,allowFirstRemoteHost} from '@/api/client'

export default function ProxyRemotes({nodes,expanded,active}){
 const vpn=nodes.filter(n=>!n.stats.proxy)
 const proxies=nodes.filter(n=>n.stats.proxy)
 const target=proxies.find(p=>p.id===expanded)?.target
 const [choice,choose]=useState(target?.id??active)
 useEffect(()=>{if(target)choose(target.id)},[expanded,target?.id])
 const current=vpn.find(n=>n.id===choice)||vpn[0]
 // Keep drafts for visited nodes without loading every VPN on first render.
 const [visited,setVisited]=useState([])
 useEffect(()=>{
  if(current)setVisited(ids=>ids.includes(current.id)?ids:[...ids,current.id])
 },[current?.id])
 if(!current)return <h2>Для настройки адресов добавьте VPN-узел</h2>
 return <section className="pr-editor">
  <header><h2>Адреса подключения</h2>
   <label>VPN-узел<select value={current.id} onChange={e=>choose(Number(e.target.value))}>
    {vpn.map(n=><option key={n.id} value={n.id}>{n.name}{n.ha?' · '+(n.ha.role==='primary'?'Основной':'Резервный'):''}</option>)}
   </select></label>
  </header>
  {vpn.filter(n=>n===current||visited.includes(n.id)).map(n=><div hidden={current!==n} key={n.id}><Addresses vpn={n} proxies={proxies}/></div>)}
 </section>
}

function Addresses({vpn,proxies}){
 const [saved,setSaved]=useState(null)
 const [hosts,setHosts]=useState([])
 const [wg,setWg]=useState(false)
 const [busy,setBusy]=useState(false)
 const [error,setError]=useState('')
 const [notice,setNotice]=useState('')
 const readonly=vpn.ha?.role==='replica'
 function reset(data){
  setSaved(data);setHosts(data.hosts);setWg(data.apply_to_wireguard);setNotice('');setError('')
 }
 async function run(fn){
  setBusy(true);setError('');setNotice('')
  try{await fn()}catch(e){setError(e.message||'Не удалось выполнить операцию')}
  finally{setBusy(false)}
 }
 const load=()=>run(async()=>reset(await getNodeRemoteHosts(vpn.id)))
 useEffect(()=>{load()},[vpn.id])
 if(!saved)return error?<button onClick={load}>{error} · Повторить</button>:<p>Загрузка адресов…</p>
 const dirty=JSON.stringify(hosts)!==JSON.stringify(saved.hosts)||wg!==saved.apply_to_wireguard
 const first=hosts[0]?.trim()
 const routes=proxies.filter(p=>p.target?.id===vpn.id)
 const change=list=>{setHosts(list);setNotice('');setError('');if(!list.length)setWg(false)}
 function move(i,j){
  const next=hosts.slice()
  next.splice(j,0,next.splice(i,1)[0]);change(next)
 }
 const save=()=>run(async()=>{
  reset(await putNodeRemoteHosts(vpn.id,hosts,wg))
  setNotice('Адреса сохранены для узла «'+vpn.name+'»')
 })
 const allow=()=>run(async()=>{
  const result=await allowFirstRemoteHost(vpn.id)
  setNotice(result.host+(result.added?' добавлен в allow-ips':' уже есть в allow-ips'))
 })
 return <>
  <div className="pr-route"><Waypoints size={16}/> {routes.length?'Прокси для входа':'Нет прокси с назначением на этот узел'}
   {routes.map(p=>{
    const used=hosts.some(h=>h.trim()===p.host)
    return <button key={p.id} disabled={used||readonly||busy||hosts.length>=8} onClick={()=>change([...hosts,p.host])}>
     {p.name} · {p.host} {used?'· в списке':<Plus size={14}/>}
    </button>
   })}
  </div>
  {readonly&&<p>Резервный узел доступен только для чтения. Измените адреса на основном узле HA.</p>}
  <fieldset disabled={readonly||busy}>
   <div className="pr-title"><strong>OpenVPN</strong><small>{hosts.length} из 8 адресов</small>
    <button disabled={hosts.length>=8} onClick={()=>change([...hosts,''])}><Plus size={15}/>Добавить адрес</button>
   </div>
   {!hosts.length&&<p>В профиле останутся исходные адреса AntiZapret.</p>}
   {hosts.map((host,i)=>{
    const proxy=proxies.find(p=>p.host===host.trim())
    const mismatch=proxy&&proxy.target?.id!==vpn.id
    return <div key={i} className="pr-line">
     <span>{i+1}</span><input aria-label={'Адрес '+(i+1)} value={host} placeholder="IPv4 или домен" onChange={e=>change(hosts.map((h,k)=>k===i?e.target.value:h))}/>
     <small data-warn={!!mismatch}>{proxy?proxy.name+' → '+(proxy.target?.name||proxy.destination_ip||'нет назначения'):i?'Дополнительный':'Первый адрес'}</small>
     <button aria-label="Выше" disabled={!i} onClick={()=>move(i,i-1)}><ArrowUp size={15}/></button>
     <button aria-label="Ниже" disabled={i===hosts.length-1} onClick={()=>move(i,i+1)}><ArrowDown size={15}/></button>
     <button aria-label="Удалить адрес" onClick={()=>change(hosts.filter((_,k)=>k!==i))}><X size={15}/></button>
     {mismatch&&<strong>Этот прокси не указывает на узел «{vpn.name}». Проверьте назначение.</strong>}
    </div>
   })}
   <label className="pr-wg"><input type="checkbox" checked={wg} disabled={!first&&!wg} onChange={e=>{setWg(e.target.checked);setNotice('')}}/>
    <span>Использовать первый адрес для WireGuard и AWG
    <small>{wg?'Адрес в профилях · '+(first||'не задан')+'. Порты сохранятся. Для AWG 2.0 настройте проброс UDP на прокси.':'WG/AWG 1.5 и AWG 2.0 используют собственный адрес. В профиле OpenVPN адреса идут в указанном порядке.'}</small></span>
   </label>
   {dirty&&<div className="fo-note">
    <strong>После сохранения · {vpn.name}</strong>
    <div>OpenVPN · {hosts.filter(h=>h.trim()).join(' → ')||'исходные адреса AntiZapret'}</div>
    <div>WG/AWG · {wg&&first?first:'собственный адрес'}</div>
    <small>Изменения попадут в новые выгрузки профилей. Назначение прокси останется прежним.</small>
   </div>}
   <footer>
    <button className="pr-save" onClick={save} disabled={!dirty||hosts.some(h=>!h.trim())}><Save size={15}/>Сохранить адреса</button>
    {dirty?<button onClick={()=>reset(saved)}>Отменить изменения</button>:<button disabled={!first} onClick={allow}><Shield size={15}/>Добавить {first||'первый адрес'} в allow-ips</button>}
    <small role="status" data-warn={!!error}>{error||notice||(dirty?'Есть изменения':'')}</small>
   </footer>
  </fieldset>
 </>
}
