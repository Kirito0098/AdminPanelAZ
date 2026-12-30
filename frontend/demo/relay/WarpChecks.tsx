import {createContext,useContext,useEffect,useState} from 'react'
import {getWarperStatus,getWarperDomains,postWarperResync} from '@/api/client'
import StatusSection from '@/components/warper/StatusSection'
import {Button} from '@/components/ui/button'
import {Input} from '@/components/ui/input'
import {Switch} from '@/components/ui/switch'
import {Search,AlertTriangle,CheckCircle2,MinusCircle,RefreshCw} from 'lucide-react'
import {useConfirmDialog} from '@/hooks/useConfirmDialog'
import {ConfirmDialogHost} from '@/components/shared/ConfirmDialog'
import {useNotifications} from '@/context/NotificationContext'

const Facts=createContext(null)
export function WarpFacts({children,status,health}){
 const [snapshot,show]=useState(null)
 const id=health?.node_id
 useEffect(()=>{
  let seq=0
  show(status?.node_id===id?status:null)
  const refresh=async e=>{
   if(e.detail!==id)return
   const n=++seq
   try{const data=await getWarperStatus();if(n===seq&&data.node_id===id)show(data)}
   catch{if(n===seq)show(null)}
  }
  window.addEventListener('warp-changed',refresh)
  return ()=>{seq++;window.removeEventListener('warp-changed',refresh)}
 },[id,status])
 const current=snapshot?.node_id===id?snapshot?.status:null
 return <Facts.Provider value={{s:current||{},health}}>{children}</Facts.Provider>
}
const flag=v=>v===true||v==='y'||v==='1'?true:v===false||v==='n'||v==='0'?false:null
function State({value,yes='Включён',no='Выключен',warn=false}){
 const state=flag(value)
 const Icon=state==null?MinusCircle:warn?AlertTriangle:CheckCircle2
 return <span className={'wp-ind '+(state==null?'':warn?'wp-caution':state?'wp-good':'')}><Icon size={14}/>{state==null?'Нет данных':state?yes:no}</span>
}
const normalize=x=>String(x||'').trim().toLowerCase().replace(/\.$/,'')
export function Lookup({dirty}){
 const {s,health}=useContext(Facts)
 const [query,change]=useState(''),[data,set]=useState(null)
 const key=normalize(query)
 useEffect(()=>{
  if(!key){set(null);return}
  let live=true
  getWarperDomains().then(x=>{if(live)set(x)}).catch(()=>{if(live)set({error:true})})
  return ()=>{live=false}
 },[s,!!key])
 const rows=(data?.domains||[]).filter(x=>{
  const name=normalize(x.domain||x.name)
  return name===key||name.startsWith('*.')&&key.endsWith(name.slice(1))
 })
 const sources={user:'Свои домены',chatgpt:'ChatGPT',gemini:'Google Gemini'}
 return <section className="wp-card wp-lookup">
  <div className="wp-heading"><h3 className="flex items-center gap-2"><Search size={16} className="text-primary"/>Проверка домена</h3></div>
  <Input type="search" aria-label="Домен для проверки" value={query} onChange={e=>change(e.target.value)} placeholder="docs.example.test"/>
  {!key&&<div className="wp-examples">{['docs','ai','github'].map(x=><button type="button" key={x} onClick={()=>change(x+'.example.test')}>{x}.example.test</button>)}</div>}
  <div aria-live="polite">
   {key&&(!/^[^\s/:]+\.[^\s/:]+$/.test(key)?<p>Введите домен без протокола и пути.</p>:!data?<p>Проверяем списки…</p>:data.error?<p>Не удалось получить списки узла.</p>:<>
    {rows.length?rows.map((x,i)=><div className="wp-line" key={i}><strong>{sources[x.type]||x.source||'Источник неизвестен'}</strong><State value={x.enabled??x.status}/></div>):<p>В доступных списках совпадений нет.</p>}
    <div className="wp-line">AZ-WARP · {health.node_name}<State value={s.active??health.active}/></div>
    <div className="wp-line">Списки и DNS<State value={s.domains?.synced} yes="Синхронизированы" no="Есть отличия" warn={s.domains?.synced===false}/></div>
   </>)}
  </div>
  <p>{dirty?'Несохранённые правки не учитываются. ':''}Проверяются сохранённые записи и явные маски. Соединение с сайтом не проверяется.</p>
 </section>
}
export function RangeFacts({disabled,apply}){
 const {s}=useContext(Facts),ip=s.ip_ranges,exported=flag(ip?.export_to_antizapret)
 return <div className="wp-ranges">
  <div className="wp-line"><div>Экспорт в AntiZapret<p>{exported==null?'Нет данных':exported?'Включён':'Выключен'}</p></div>
   {exported==null?<div className="flex flex-wrap gap-2">{[true,false].map(v=><Button variant="outline" size="sm" key={String(v)} disabled={disabled} onClick={()=>apply(v)}>{v?'Включить':'Выключить'}</Button>)}</div>:<Switch aria-label="Экспорт в AntiZapret" checked={exported} disabled={disabled} onCheckedChange={apply}/>}</div>
  <div className="wp-line">Маршруты на узле <strong>{ip?.routes_count??'Нет данных'}</strong></div>
  <div className="wp-line">Список IP<State value={ip?.synced} yes="Применён" no="Есть отличия" warn={ip?.synced===false}/></div>
 </div>
}
export function UpdatedStatus(props){
 const {s}=useContext(Facts)
 return <StatusSection {...props} status={{...props.status,status:s}}/>
}
export function Conflict({draft}){

 const {s}=useContext(Facts)
 if(draft&&draft!==s.subnet?.fake){
  const [addr,len]=draft.trim().split('/')
  if(!/^\d{1,3}(\.\d{1,3}){3}$/.test(addr)||addr.split('.').some(v=>Number(v)>255)||!/^\d{1,2}$/.test(len)||Number(len)>32)return <p role="alert">Проверьте адрес и длину префикса IPv4.</p>
  const num=ip=>ip.split('.').reduce((n,x)=>n*256+Number(x),0)
  const hit=['10.1.0.0/24','10.2.0.0/24','198.18.0.0/15','172.16.0.0/12'].find(range=>{
   const [base,bits]=range.split('/'),block=2**(32-Math.min(Number(bits),Number(len)))
   return Math.floor(num(addr)/block)===Math.floor(num(base)/block)
  })
  return hit?<p className="wp-caution" role="alert">Пересечение с {hit} на демоузле. Выберите другую подсеть.</p>:<p>В известных сетях демоузла пересечений нет.</p>
 }
 return <div className="wp-line">Текущая подсеть<State value={s.subnet?.conflict} yes="Конфликт подсетей" no="Конфликтов нет" warn={s.subnet?.conflict===true}/></div>
}
export function HealthChecks(){
 const {s,health}=useContext(Facts),ip=s.ip_ranges
 const {confirm,dialogProps}=useConfirmDialog(),{success,error}=useNotifications()
 const [busy,lock]=useState(false)
 const full=s.fullvpn_warp_resolve??s.fullvpn
 const need=ip?.synced===false||s.domains?.synced===false||s.kresd?.patched===false||flag(full)===true&&s.kresd?.fullvpn_patched===false
 const run=()=>confirm({title:'Восстановить правила AZ-WARP?',description:'На узле «'+health.node_name+'» повторно применятся правила, маршруты и патч DNS. Подключения могут кратковременно прерваться.',confirmLabel:'Восстановить правила',destructive:true,onConfirm:async()=>{
  lock(true)
  try{const result=await postWarperResync();success(result.message||'Запрос отправлен')}
  catch(e){error(e.message)}finally{lock(false)}
 }})
 return <div className="wp-checks">
  <ConfirmDialogHost dialogProps={dialogProps}/>
  <div className="wp-checkgrid">
   <div className="wp-line">Домены и DNS<State value={s.domains?.synced} yes="Синхронизированы" no="Есть отличия" warn={s.domains?.synced===false}/></div>
   <div className="wp-line">IP-подсети · {ip?.count??'—'}<State value={ip?.synced} yes="Применены" no="Есть отличия" warn={ip?.synced===false}/></div>
   <Conflict/>
   <div className="wp-line">Маршруты на узле<strong>{ip?.routes_count??'Нет данных'}</strong></div>
   <div className="wp-line">Патч DNS для FullVPN<State value={s.kresd?.fullvpn_patched} yes="Установлен" no={flag(full)===false?'Не требуется':'Не установлен'} warn={flag(full)===true&&s.kresd?.fullvpn_patched===false}/></div>
   <div className="wp-line">Экспорт в AntiZapret<State value={ip?.export_to_antizapret}/></div>
  </div>
  {s.subnet?.conflict&&<p role="alert">Подсеть {s.subnet.fake} пересекается с другой сетью. Выберите свободную подсеть в настройках «Сеть и sing-box».</p>}
  {need&&s.active&&!health.conflict_antizapret_warp&&<div className="wp-repair"><p>Состояние узла отличается от сохранённых настроек.</p><Button variant="outline" size="sm" disabled={busy} onClick={run}><RefreshCw size={14}/>Восстановить правила</Button></div>}
 </div>
}

import {Select,SelectContent,SelectItem,SelectTrigger,SelectValue} from '@/components/ui/select'
import {apiFetch} from '@/api/http'
export function WarpExamples({id,health,loading,restart}){
 const {error}=useNotifications()
 const [busy,lock]=useState(false)
 const {confirm,dialogProps}=useConfirmDialog()
 const apply=async example=>{
  lock(true)
  try{await apiFetch('/warper/scenario',{method:'POST',body:JSON.stringify({id,example})});restart()}
  catch(e){error(e.message);lock(false)}
 }
 const choose=example=>{
  if(document.querySelector('.wp-settings[data-updating=true]'))return error('Дождитесь завершения обновления')
  if(document.querySelector('[data-warp-dirty=true]'))return confirm({title:'Открыть другой пример?',description:'Несохранённые изменения формы будут сброшены.',confirmLabel:'Сбросить и открыть',destructive:true,onConfirm:()=>apply(example)})
  void apply(example)
 }
 return <div className="wp-samples">
  <ConfirmDialogHost dialogProps={dialogProps}/>
  <Select value="" onValueChange={choose} disabled={loading||busy||!id}>
   <SelectTrigger aria-label="Сценарии AZ-WARP"><SelectValue placeholder="Демо · сценарии"/></SelectTrigger>
   <SelectContent>
    <SelectItem value="normal">Обычное состояние</SelectItem>
    <SelectItem value="offline">Узел не отвечает</SelectItem>
    {(health?.installed||health?.missing_components?.length>0)&&<>
     <SelectItem value="partial">Ошибка загрузки трафика</SelectItem>
     <SelectItem value="broken">Не хватает компонентов</SelectItem>
     <SelectItem value="compatible">Встроенный WARP включён</SelectItem>
     <SelectItem value="legacy">Конфликт со старым агентом</SelectItem>
     <SelectItem value="pending">Прерванное обновление</SelectItem>
    </>}
   </SelectContent>
  </Select>
 </div>
}
