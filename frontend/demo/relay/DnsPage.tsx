import {useEffect,useState,useRef} from 'react'
import {Globe,Server,ShieldCheck,Save,RefreshCw,Network} from 'lucide-react'
import {getDnsServers,getDnsAaaa,applyDnsServers,setDnsAaaa} from '@/api/client'
import {useNode} from '@/context/NodeContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useNotifications} from '@/context/NotificationContext'
import {useConfirmDialog} from '@/hooks/useConfirmDialog'
import {ConfirmDialogHost} from '@/components/shared/ConfirmDialog'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'


export default function DnsPage(){
 const drafts=useRef(new Map())
 const {activeNode,loading}=useNode()
 if(loading)return <p>Загрузка узла…</p>
 if(!activeNode||activeNode.node_kind==='proxy')return <p>Выберите VPN-узел для настройки DNS.</p>
 return <DnsEditor key={activeNode.id} node={activeNode} drafts={drafts.current}/>
}
function DnsEditor({node,drafts}){
 const readonly=useHaReplicaReadonly()
 const {success,error}=useNotifications()
 const {confirm,dialogProps}=useConfirmDialog()
 const [saved,setSaved]=useState(null), [draft,setDraft]=useState(null), [aaaa,setAaaa]=useState(null)
 const [loadError,setLoadError]=useState(''),[rev,setRev]=useState(0),[busy,setBusy]=useState(false)
 const dirty=!!saved&&(saved.antizapret!==draft.antizapret||saved.vpn!==draft.vpn)
 useUnsavedGuard(dirty)
 useEffect(()=>{if(saved){if(dirty)drafts.set(node.id,draft);else drafts.delete(node.id)}},[saved,draft,dirty,node.id,drafts])
 useEffect(()=>{
  let live=true
  setLoadError('');setSaved(null)
  Promise.all([getDnsServers(),getDnsAaaa()]).then(([config,modes])=>{
   if(live){setSaved(config);setDraft(drafts.get(node.id)??config);setAaaa(modes)}
  }).catch(e=>{if(live)setLoadError(e.message)})
  return ()=>{live=false}
 },[rev])
 if(loadError)return <div role="alert">{loadError} <Button onClick={()=>setRev(rev+1)}>Повторить</Button></div>
 if(!saved)return <p>Загрузка DNS…</p>
 const disabled=busy||readonly
 const label=(cfg,k)=>saved[k+'_options'].find(o=>o.value===cfg[k])?.label||cfg[k]
 const effective=cfg=>cfg.vpn==='1'&&cfg.antizapret!=='1'?label(cfg,'antizapret'):'Международные DNS'
 const commit=async(target?:string)=>{
  setBusy(true)
  try{
   if(target){
    const modes=await setDnsAaaa(target,aaaa[target]!=='nodata')
    setAaaa(modes)
    success('Ответ на AAAA изменён в демо')
   }else{
    const next=await applyDnsServers(Number(draft.antizapret),Number(draft.vpn))
    drafts.delete(node.id);setSaved(next);setDraft(next)
    success('DNS обновлён в демо · '+node.name)
   }
  }catch(e){error(e.message)}finally{setBusy(false)}
 }
 const apply=()=>confirm({
  title:'Применить DNS на узле «'+node.name+'»?',
  description:<div className="dn-review">
   <strong>AntiZapret</strong><p>{label(saved,'antizapret')} → {label(draft,'antizapret')}</p>
   <strong>Полный VPN</strong><p>{label(draft,'vpn')} · {effective(draft)}</p>
  </div>,
  alert:{variant:'warning',title:'Перезапуск двух DNS-служб',children:'На рабочем узле запросы клиентов могут прерваться на несколько секунд. В демо изменения хранятся до перезагрузки.'},
  confirmLabel:'Применить DNS',onConfirm:()=>commit()
 })
 const options=k=>saved[k+'_options'].map(o=>{
  const selected=draft[k]===o.value
  const hint=k==='antizapret'?o.hint:o.value==='2'?'По умолчанию используются международные DNS. Клиент может указать свой сервер.':draft.antizapret==='1'?'Для набора «Для России» полный VPN использует международные DNS.':'Сейчас выбран набор «'+label(draft,'antizapret')+'».'
  return <label key={o.value} className="dn-option">
   <input type="radio" name={k} value={o.value} checked={selected} disabled={disabled} onChange={()=>setDraft({...draft,[k]:o.value})}/>
   <span><strong>{o.label}{saved[k]===o.value&&<em>Действует</em>}</strong><small>{hint}</small></span>
  </label>
 })
 const modes=[['antizapret','AntiZapret'],['vpn','Полный VPN']]
 return <div className="dn-page">
  <header><div><h1>DNS</h1><p><Server size={14}/>{node.name} <span>·</span> Knot Resolver</p></div>
   <div className="dn-actions">
    {dirty?<Button variant="outline" disabled={busy} onClick={()=>setDraft(saved)}>Сбросить</Button>:<Button variant="outline" disabled={busy} onClick={()=>setRev(rev+1)}><RefreshCw size={15}/>Обновить</Button>}
    <Button disabled={!dirty||disabled} onClick={apply}><Save size={15}/>Применить DNS</Button>
   </div>
  </header>
  {readonly&&<p>Реплика HA доступна для чтения. Меняйте DNS на основном узле.</p>}
  {[...saved.warnings,...(aaaa.warnings||[])].map(w=><p key={w} role="alert">{w}</p>)}
  <div className="dn-grid">
   {saved.supported?<>
    <section><header><Globe/><div><h2>AntiZapret</h2><p>DNS для профилей antizapret-*</p></div><code>kresd@1</code></header>
     <fieldset aria-label="DNS AntiZapret">{options('antizapret')}</fieldset>
    </section>
    <section><header><ShieldCheck/><div><h2>Полный VPN</h2><p>DNS для профилей vpn-*</p></div><code>kresd@2</code></header>
     <fieldset aria-label="DNS полного VPN">{options('vpn')}</fieldset>
    </section></>:<section>Выбор DNS недоступен в установленной версии AntiZapret-VPN.</section>}
   <section><header><Network/><div><h2>Ответы на запросы IPv6</h2><p>Как отвечать на запросы AAAA</p></div></header>
    {modes.map(([target,title])=>{
     const custom=aaaa[target]==='custom',nodata=aaaa[target]==='nodata'
     return <div key={target} className="dn-switch"><div><strong>{title}</strong>
      <small>{custom?'Ручная настройка в редакторе файлов':nodata?'NODATA · без IPv6-адреса':'Возвращать адрес ::'}</small></div>
      <Switch aria-label={title+' · NODATA'} checked={nodata} disabled={disabled||custom||dirty} onCheckedChange={()=>confirm({
       title:title+' · '+(nodata?'Вернуть ответ ::?':'Включить NODATA?'),
       description:'На узле «'+node.name+'» перезапустится DNS-служба для этого режима. Клиенты могут хранить прежний ответ до суток. В демо служба не перезапускается.',
       confirmLabel:nodata?'Вернуть ::':'Включить NODATA',onConfirm:()=>commit(target)
      })}/>
     </div>
    })}
    <footer>{dirty?'Сначала примените или сбросьте изменения DNS.':'NODATA сообщает клиенту, что у домена нет IPv6-адреса. Режим меняется отдельно для каждого профиля VPN.'}</footer>
   </section>
  </div>
  {dirty&&<div className="dn-pending" role="status"><span>После применения · AntiZapret — {label(draft,'antizapret')} · Полный VPN — {effective(draft)}</span><Button disabled={disabled} onClick={apply}>Применить</Button></div>}
  <ConfirmDialogHost dialogProps={dialogProps}/>
 </div>
}
