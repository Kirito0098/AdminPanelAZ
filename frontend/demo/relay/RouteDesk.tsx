import {useAuth as useRelayAuth} from '@/context/AuthContext'
import {useFeatureModules as useRelayFeatures} from '@/context/FeatureModulesContext'
import {Link as RelayLink} from 'react-router-dom'
import {useState} from 'react'
import {ArrowRight, Plus, Minus, Check, Globe2, Search, Layers, SlidersHorizontal, ChevronRight, ArrowRightLeft, BookOpen, Pause, Play, RefreshCw, MoreHorizontal} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'
import {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuItem} from '@/components/ui/dropdown-menu'
import {DOCS} from '@/lib/docsUrls'
function valid(ip){return ip.split('.').length===4&&ip.split('.').every(n=>/^(0|[1-9]\d{0,2})$/.test(n)&&+n<256)}
const num=s=>s.split('.').reduce((n,x)=>n*256+Number(x),0)
function contains(net,ip){
 const [addr,len]=net.split('/')
 if(!valid(addr)||!(+len>=0&&+len<=32))return false
 const block=2**(32-Number(len))
 return Math.floor(num(addr)/block)===Math.floor(num(ip)/block)
}
function diff(data){
 const current=data.active||[],owners=new Map()
 for(const p of data.providers)if(p.enabled)for(const line of p.content.split('\n')){
  const net=line.split('#')[0].trim()
  if(net)owners.set(net,[...(owners.get(net)||[]),p.name])
 }
 const next=[...owners.keys()]
 return {owners,current,next,added:next.filter(n=>!current.includes(n)),removed:current.filter(n=>!owners.has(n))}
}
export function DeskHead({data,node,auto,toggle,refresh,sync,apply,busy,locked}){
 const {user:relayUser}=useRelayAuth(),{isEnabled:relayEnabled}=useRelayFeatures()
 const canDeliver=relayUser?.role==='admin'&&relayEnabled('qr_downloads')
 const {added,removed}=diff(data)
 return <header className="rt-head"><div><h1>Маршрутизация</h1><span className="rt-node" data-on={node?.status==='online'}>{node?.name||data.node_name}</span></div>
 <div><Button variant="outline" disabled={busy} onClick={refresh} aria-label="Обновить данные" title="Обновить данные"><RefreshCw size={16}/></Button>
 <DropdownMenu><DropdownMenuTrigger asChild><Button variant="outline" aria-label="Меню маршрутизации"><MoreHorizontal size={17}/></Button></DropdownMenuTrigger>
 <DropdownMenuContent align="end">{canDeliver&&relayEnabled('openvpn')&&<DropdownMenuItem asChild><RelayLink to="/settings/config_delivery?part=routes"><Layers/>Файлы для роутеров</RelayLink></DropdownMenuItem>}<DropdownMenuItem onSelect={toggle}>{auto?<Pause/>:<Play/>}{auto?'Приостановить автообновление':'Включить автообновление'}</DropdownMenuItem>
 <DropdownMenuItem disabled={busy||locked} onSelect={sync}><ArrowRightLeft/>Синхронизировать списки</DropdownMenuItem>
 <DropdownMenuItem asChild><a href={DOCS.routing.replace(/\/blob\/[^/]+\/docs\//,'/blob/design/relay-demo/docs/')} target="_blank" rel="noopener"><BookOpen/>Инструкция</a></DropdownMenuItem></DropdownMenuContent></DropdownMenu>
 <Button disabled={busy||locked} onClick={apply}>Применить {added.length+removed.length>0&&<b>{added.length+removed.length}</b>}</Button></div></header>
}
export function Changes({data}){
 const {added,removed,owners}=diff(data)
 return <span className="rt-diff">{added.map(n=><span key={n}><Plus/>{n}<small>{owners.get(n).join(', ')}</small></span>)}{removed.map(n=><span key={n} className="rt-remove"><Minus/>{n}<small>Исключение</small></span>)}
 {!added.length&&!removed.length&&<span><Check/>Состав сетей совпадает</span>}</span>
}
export function RouteDesk({data,toggle,locked,go}){
 const {current,next,added,removed}=diff(data)
 const [query,set]=useState(''),ip=query.trim(),matched=list=>list.filter(n=>contains(n,ip))
 const ready=valid(ip)
 const before=ready?matched(current):[],after=ready?matched(next):[]
 const found=ready?data.providers.flatMap(p=>{
  const networks=matched([...new Set<string>(p.content.split('\n').map(line=>line.split('#')[0].trim()).filter(Boolean))])
  return networks.length?[{...p,networks}]:[]
 }):[]
 const changes=added.length+removed.length
 return <div className="rt-grid">
 <section className="rt-preview"><div className="rt-title"><ArrowRightLeft/><h2>Изменения сетей</h2><small>{changes?'До применения':'Применено'}</small></div>
 <div className="rt-comparison"><div><span>На узле</span><strong>{current.length}</strong></div><ArrowRight/><div><span>После применения</span><strong>{next.length}</strong></div>
 <div className="rt-count"><span>+{added.length}</span><span>−{removed.length}</span></div></div>
 <Changes data={data}/><p>Последнее применение · {new Date(data.applied).toLocaleString('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'})}</p></section>
 <section className="rt-check"><div className="rt-title"><Globe2/><h2>Проверка IP по спискам</h2></div>
 <p>Введите IPv4, чтобы узнать, в каких списках есть адрес и какие из них включены.</p>
 <label><Search/><input aria-label="Проверить IPv4" placeholder="Введите IPv4" value={query} onChange={e=>set(e.target.value)}/></label>
 {!ip?<div className="rt-samples">Примеры {['198.51.100.8','203.0.113.150'].map(v=><button key={v} onClick={()=>set(v)}>{v}</button>)}</div>:
 <div aria-live="polite" className="rt-result">{ready?<>

 {found.length?found.map(p=><div key={p.filename} className="rt-ip-match">
 <span><strong>{p.name}</strong><small>{p.networks.join(', ')}</small></span>
 <b className={p.enabled?'rt-ip-on':''}>{p.enabled?'Список включён':'Список выключен'}</b>
 </div>):<strong>Адрес не найден в списках провайдеров</strong>}
 <div className="rt-ip-now"><span>В маршрутах узла сейчас</span><b>{before.length?'Есть':'Нет'}</b></div>
 <div><span>После применения</span><b>{after.length?(before.length?'Останется':'Появится'):(before.length?'Будет исключён':'Не появится')}</b></div>
 {before.some(n=>!after.includes(n))&&<p>Сейчас адрес входит в сеть {before.join(', ')}.</p>}
 </>:'Введите IPv4 целиком, например 192.0.2.1'}</div>}
 <p>Демо проверяет только списки. Доступность адреса не проверяется.</p></section>
 <section className="rt-list"><div className="rt-title"><Layers/><h2>Списки провайдеров</h2><button onClick={()=>go('providers')}>Управление <ChevronRight/></button></div>
 {data.providers.map(p=><div key={p.filename} className="rt-entry"><Switch aria-label={'Список '+p.name} checked={p.enabled} disabled={locked} onCheckedChange={v=>toggle(p.filename,v,p.name)}/><b>{p.name}</b><code>{p.filename}</code><span>{p.cidr_count} CIDR</span><small>{p.enabled?'Включён':'Выключен'}</small></div>)}</section>
 </div>
}
