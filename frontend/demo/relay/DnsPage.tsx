import {useEffect,useState,useRef} from 'react'
import {Globe,Server,ShieldCheck,Save,RefreshCw,Network,Plus,Trash2} from 'lucide-react'
import {getDnsServers,getDnsAaaa,setDnsAaaa} from '@/api/client'
import {useNode} from '@/context/NodeContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useNotifications} from '@/context/NotificationContext'
import {useConfirmDialog} from '@/hooks/useConfirmDialog'
import {ConfirmDialogHost} from '@/components/shared/ConfirmDialog'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'


import {apiFetch} from '@/api/http'
import {dnsAddressErrors} from './dnsAddresses'
const scopes=['antizapret','vpn']
const listFor=(cfg,key)=>cfg.custom[key].length?cfg.custom[key]:['']
const errorsFor=(cfg,key)=>cfg[key]==='custom'?dnsAddressErrors(listFor(cfg,key)):[]
const payload=cfg=>Object.fromEntries(scopes.map(k=>[k,cfg[k]==='custom'?'custom':Number(cfg[k])]))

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
 const dirty=!!saved&&scopes.some(k=>saved[k]!==draft[k]||draft[k]==='custom'&&JSON.stringify(saved.custom[k])!==JSON.stringify(draft.custom[k]))
 const pendingElsewhere=[...drafts.keys()].some(id=>id!==node.id)
 useUnsavedGuard(dirty||pendingElsewhere)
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
 const invalid=scopes.some(k=>errorsFor(draft,k).some(Boolean))
 const label=(cfg,k)=>cfg[k]==='custom'?(errorsFor(cfg,k).some(Boolean)?'Проверьте адреса':cfg.custom[k].join(', ')):saved[k+'_options'].find(o=>o.value===cfg[k])?.label||cfg[k]
 const effective=cfg=>cfg.vpn==='custom'?label(cfg,'vpn'):cfg.vpn==='1'&&cfg.antizapret!=='1'?label(cfg,'antizapret'):'Международные DNS'
 const commit=async(target?:string)=>{
  setBusy(true)
  try{
   if(target){
    const modes=await setDnsAaaa(target,aaaa[target]!=='nodata')
    setAaaa(modes)
    success('Ответ на AAAA изменён в демо')
   }else{
    // Demo extension only. The live endpoint currently accepts numeric choices.
    const next=await apiFetch('/dns-servers',{method:'PUT',body:JSON.stringify({...payload(draft),custom:draft.custom})})
    drafts.delete(node.id);setSaved(next);setDraft(next)
    success('DNS обновлён в демо · '+node.name)
   }
  }catch(e){error(e.message)}finally{setBusy(false)}
 }
 const summary=text=>text.length>44?text.slice(0,40)+"…":text
 const apply=()=>confirm({
  title:'Применить DNS на узле «'+node.name+'»?',
  description:<div className="dn-review">
   <strong>AntiZapret</strong><p>{label(saved,'antizapret')} → {label(draft,'antizapret')}</p>
   <strong>Полный VPN</strong><p>{effective(saved)} → {effective(draft)}{draft.vpn!=='custom'&&' · '+label(draft,'vpn')}</p>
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
 const editor=k=>{
  const name=k==='vpn'?'Полный VPN':'AntiZapret'
  const selected=draft[k]==='custom'
  const list=listFor(draft,k)
  const errors=errorsFor(draft,k)
  const update=values=>setDraft({...draft,custom:{...draft.custom,[k]:values}})
  return <div className="dn-custom">
   <label className="dn-option">
    <input type="radio" name={k} value="custom" checked={selected} disabled={disabled} onChange={()=>setDraft({...draft,[k]:'custom'})}/>
    <span><strong>Свои DNS-серверы{saved[k]==='custom'&&<em>Действует</em>}</strong>
     <small>{!selected&&draft.custom[k].length?draft.custom[k].join(', '):'Указать IP-адреса на узле'}</small></span>
   </label>
   {selected&&<div className="dn-fields">
    {list.map((ip,i)=><div key={i}>
     <div className="dn-address"><input aria-label={name+' · DNS '+(i+1)} disabled={disabled} value={ip} spellCheck={false} autoComplete="off" placeholder="IPv4 или IPv6" aria-invalid={Boolean(ip&&errors[i])} onChange={e=>update(list.map((v,j)=>i===j?e.target.value:v))}/>
      {list.length>1&&<button type="button" disabled={disabled} aria-label={'Удалить DNS '+(i+1)+' · '+name} onClick={()=>update(list.filter((_,j)=>j!==i))}><Trash2 size={15}/></button>}
     </div>
     {errors[i]&&<small className={ip?'dn-error':''}>{errors[i]}</small>}
    </div>)}
    <button className="dn-add" type="button" disabled={disabled||errors.some(Boolean)} onClick={()=>update([...list,''])}><Plus size={14}/>Добавить сервер</button>

   </div>}
  </div>
 }
 const modes=[['antizapret','AntiZapret'],['vpn','Полный VPN']]
 return <div className="dn-page">
  <header><div><h1>DNS</h1><p><Server size={14}/>{node.name} <span>·</span> Knot Resolver</p></div>
   <div className="dn-actions">
    {dirty?<Button variant="outline" disabled={busy} onClick={()=>setDraft(saved)}>Сбросить</Button>:<Button variant="outline" disabled={busy} onClick={()=>setRev(rev+1)}><RefreshCw size={15}/>Обновить</Button>}
    <Button disabled={!dirty||disabled||invalid} onClick={apply}><Save size={15}/>Применить DNS</Button>
   </div>
  </header>
  {pendingElsewhere&&<p role="status">На другом узле остались несохранённые изменения DNS. Вернитесь к нему перед выходом из раздела.</p>}
  {readonly&&<p>Реплика HA доступна для чтения. Меняйте DNS на основном узле.</p>}
  {[...saved.warnings,...(aaaa.warnings||[])].map(w=><p key={w} role="alert">{w}</p>)}
  {scopes.some(k=>draft[k]==="custom")&&<aside className="dn-reinstall"><strong>Свои DNS при переустановке</strong><small>Установщик AntiZapret-VPN может заменить адреса. Автовосстановление запланировано. В демо настройки хранятся до перезагрузки страницы.</small></aside>}
  <div className="dn-grid">
   {saved.supported?<>
    <section><header><Globe/><div><h2>AntiZapret</h2><p>DNS для профилей antizapret-*</p></div><code>kresd@1</code></header>
     <fieldset aria-label="DNS AntiZapret">{options('antizapret')}{editor('antizapret')}</fieldset>
    </section>
    <section><header><ShieldCheck/><div><h2>Полный VPN</h2><p>DNS для профилей vpn-*</p></div><code>kresd@2</code></header>
     <fieldset aria-label="DNS полного VPN">{options('vpn')}{editor('vpn')}</fieldset>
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
  {dirty&&<div className="dn-pending" role="status"><span hidden={invalid}>После применения · AntiZapret — {summary(label(draft,'antizapret'))} · Полный VPN — {summary(effective(draft))}</span>{invalid&&<span>Проверьте адреса DNS</span>}<Button disabled={disabled||invalid} onClick={apply}>Применить</Button></div>}
  <ConfirmDialogHost dialogProps={dialogProps}/>
 </div>
}


