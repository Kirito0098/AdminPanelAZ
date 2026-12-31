import {useEffect,useState} from 'react'
import {Link,Navigate} from 'react-router-dom'
import {ArrowRight,ShieldCheck,Smartphone,Undo2,Users,Route} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Input} from '@/components/ui/input'
import {getSecuritySettings,updateSecuritySettings} from '@/api/client'
import {getPortalAppLinks,updatePortalAppLinks} from '@/api/portal'
import {PORTAL_APP_PROTOCOLS as protocols,PORTAL_OS_OPTIONS as systems,type PortalAppLinks} from '@/lib/portalAppDownloads'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useNotifications} from '@/context/NotificationContext'
import RouteResultsPanel from '@/components/settings/RouteResultsPanel'

function Retry({retry}){
 return <section>Не удалось загрузить настройки.<Button variant="outline" onClick={retry}>Повторить</Button></section>
}
function Apps(){
 const [active,pick]=useState(protocols[0])
 const [saved,setSaved]=useState<PortalAppLinks>({}),[draft,setDraft]=useState<PortalAppLinks>({})
 const [defaults,setDefaults]=useState<PortalAppLinks>({})
 const [state,set]=useState('loading')
 const [savedNow,mark]=useState(false)
 const {error,warning}=useNotifications()
 function apply(data){
  setSaved(data.links||{})
  setDraft(data.links||{})
  setDefaults(data.defaults||{})
  set('ready')
 }
 function load(){
  set('loading')
  getPortalAppLinks().then(apply).catch(()=>set('failed'))
 }
 useEffect(load,[])
 const cells=protocols.flatMap(p=>systems.map(os=>{
  const value=draft[p.id]?.[os.id]||''
  const changed=value!==(saved[p.id]?.[os.id]||'')
  const invalid=value&&(value.length>500||!/^https?:\/\/[^\s]+$/.test(value)||!URL.canParse(value))
  return {p,os,value,changed,invalid}
 }))
 const changes=cells.filter(c=>c.changed)
 const invalid=cells.filter(c=>c.invalid)
 useUnsavedGuard(changes.length>0)
 const busy=state==='saving'
 async function save(){
  set('saving')
  const links:PortalAppLinks={}
  for(const {p,os,value} of cells)if(value)(links[p.id]??={})[os.id]=value
  try{
   const data=await updatePortalAppLinks(links)
   apply(data)
   if(data.warnings?.length)warning(data.warnings.join('; '))
   else mark(true)
  }catch{set('ready');error('Не удалось сохранить ссылки')}
 }
 if(state==='failed')return <Retry retry={load}/>
 if(state==='loading')return <p>Загрузка ссылок…</p>
 return <section>
  <div className="st-line"><h2><Smartphone/>Ссылки на приложения</h2><Link to="/users?tab=portal">Портал и коды <ArrowRight/></Link></div>
  <small>Эти ссылки видят все абоненты на портале. Оставьте поле пустым, чтобы использовать официальный адрес.</small>
  <div className="st-picks" role="group" aria-label="Протокол">{protocols.map(p=>
   <button key={p.id} aria-pressed={p===active} onClick={()=>pick(p)}>{p.label}{invalid.some(c=>c.p===p)?' !':changes.some(c=>c.p===p)?' •':''}</button>)}</div>
  <div className="st-line"><b>{active.hint}</b><Button variant="ghost" disabled={busy||!cells.some(c=>c.p===active&&c.value)} onClick={()=>setDraft({...draft,[active.id]:{}})}><Undo2 size={15}/>Сбросить для {active.label}</Button></div>
  <div>{cells.filter(c=>c.p===active).map(({os,value,changed,invalid})=>
   <label key={active.id+os.id} className="vd-cell">
    <span><b>{os.label}</b><small>{changed?'Изменено':value?'Своя ссылка':'Официальная'}</small></span>
    <div><Input type="url" disabled={busy} placeholder={defaults[active.id]?.[os.id]} value={value} aria-invalid={!!invalid}
     onChange={e=>setDraft({...draft,[active.id]:{...draft[active.id],[os.id]:e.target.value.trim()}})}/>
     {invalid&&<small role="alert">{value.length>500?'Допустимо до 500 символов':'Укажите полный адрес с https:// или http://'}</small>}</div>
   </label>)}</div>
  <details key={active.id}><summary>Какие ссылки увидят абоненты после сохранения</summary>
   {cells.filter(c=>c.p===active).map(({os,invalid,value})=><div key={os.id} className="vd-cell"><b>{os.label}</b><small>{invalid?'Исправьте адрес':value||defaults[active.id]?.[os.id]}</small></div>)}
  </details>
  <div className="st-line"><small aria-live="polite">{invalid.length?'Проверьте адреса · '+invalid.map(c=>c.p.label+' / '+c.os.label).join(', '):changes.length?'Изменено ссылок · '+changes.length:savedNow?'Ссылки сохранены':'Нет изменений'}</small>
   <div className="vd-buttons"><Button variant="outline" disabled={!changes.length||busy} onClick={()=>setDraft(saved)}>Отменить</Button>
   <Button disabled={!changes.length||busy||!!invalid.length} onClick={save}>{busy?'Сохранение…':'Сохранить ссылки'}</Button></div></div>
 </section>
}

function Files({standalone}){
 const {isEnabled}=useFeatureModules()
 const enabled=isEnabled('openvpn')
 const [state,set]=useState('loading'),[access,allow]=useState(false)
 const {error}=useNotifications()
 function load(){
  set('loading')
  getSecuritySettings().then(data=>{allow(!!data.public_download_enabled);set('ready')}).catch(()=>set('failed'))
 }
 useEffect(()=>{if(enabled)load()},[enabled])
 async function change(){
  set('saving')
  try{allow((await updateSecuritySettings({public_download_enabled:!access})).public_download_enabled)}
  catch{error('Не удалось изменить доступ')}
  finally{set('ready')}
 }
 if(!enabled)return <section>Для файлов маршрутов нужен модуль OpenVPN.</section>
 if(state==='failed')return <Retry retry={load}/>
 if(state==='loading')return <p>Загрузка настроек…</p>
 return <>
  <section className="vd-access"><div><h2><ShieldCheck/>{access?'Доступ по ссылке открыт':'Требуется вход в панель'}</h2>
   <small>{access?'Любой со ссылкой может скачать маршруты активного узла.':'Только пользователи панели могут скачивать файлы.'} Разрешение общее для всех узлов.</small></div>
   {standalone?<Button disabled={state==='saving'} onClick={change}>{access?'Закрыть доступ по ссылке':'Открыть доступ по ссылке'}</Button>:<Button variant="outline" asChild><Link to="/settings/config_delivery?part=public">Настроить доступ <ArrowRight/></Link></Button>}</section>
  <div className="vd-files"><RouteResultsPanel showPublicLinks={access}/></div>
  <div className="st-line"><Link to="/routing"><Route/>Маршрутизация</Link><Link to="/users?tab=portal"><Users/>Портал и коды</Link></div>
 </>
}
export default function Delivery({part}){
 const {isEnabled}=useFeatureModules()
 if(!isEnabled('openvpn')&&part==='config_delivery')return <Navigate replace to="/settings/config_delivery?part=apps"/>
 return <div className="st vd">{part==='apps'?<Apps/>:<Files standalone={part==='public'}/>}</div>
}
