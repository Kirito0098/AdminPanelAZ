import {apiFetch} from '@/api/http'
import {useEffect,useState} from 'react'
import {getBufferGuardSettings,getBufferGuardEvents,putBufferGuardSettings,scanBufferGuard} from '@/api/client'
import {useNotifications} from '@/context/NotificationContext'
import {useConfirmDialog} from '@/hooks/useConfirmDialog'
import {ConfirmDialogHost} from '@/components/shared/ConfirmDialog'
import {Button} from '@/components/ui/button'
import {Input} from '@/components/ui/input'
import {Switch} from '@/components/ui/switch'
import {Select,SelectTrigger,SelectValue,SelectItem,SelectContent} from '@/components/ui/select'
import {ShieldCheck,History,ScanLine} from 'lucide-react'
const modes={notify:'Только уведомлять',kill:'Отключать клиента',kill_restart:'Отключать и перезапускать службу',kill_restart_temp_ban:'Отключать, перезапускать и блокировать'}
const fields=[
 ['threshold_count','Порог ошибок',10,1000000],
 ['window_seconds','Окно проверки, с',10,600],
 ['escalate_after_seconds','До перезапуска, с',5,300],
 ['cooldown_minutes','Пауза между действиями, мин',1,1440],
 ['temp_ban_minutes','Блокировка, мин',5,10080]
]
const stamp=v=>new Date(v).toLocaleString('ru-RU')
const outcomes={banned:'Временная блокировка',restarted:'Служба перезапущена',killed:'Клиент отключён',notified:'Порог достигнут',threshold:'Порог достигнут',ok:'Ниже порога',skipped:'Пропущено',failed:'Ошибка действия'}
const actionNames={kill:'отключение клиента',restart:'перезапуск службы',temp_ban:'временная блокировка',escalation_check:'повторная проверка'}
function GuardEvent({x}){
 let info={}
 try{info=JSON.parse(x.detail||'{}')||{}}catch{}
 const unread=x.result==='failed'&&(info.sample_ok===false||x.error_count===0)
 return <details>
  <summary><span><strong>{x.unit}</strong><p>{stamp(x.created_at)} · {x.manual?'Вручную':'Автоматически'}</p></span>
   <b className={x.result==='ok'?'ov-ok':x.result==='failed'?'text-destructive':'ov-warn'}>{unread?'Журнал недоступен':outcomes[x.result]||'Нет данных'}</b>
  </summary>
  {unread?<p>{info.error||'Не удалось прочитать журнал. Число ошибок неизвестно.'}</p>:<p>Ошибки ENOBUFS · {x.error_count} за {x.window_seconds} с</p>}
  {x.common_name&&<p>Клиент · {x.common_name}{x.real_address&&' · '+x.real_address}</p>}
  <p>{x.manual?'Ручная проверка без действий':'Режим · '+modes[x.mode]}</p>
  {!x.manual&&!!x.actions?.length&&<p>Запрошенные действия · {x.actions.map(a=>actionNames[a]||a).join(', ')}</p>}
  {x.result==='failed'&&!unread&&<p>Действие не выполнено. Проверьте журнал узла.</p>}
  {x.ban_expires_at&&<p className="ov-warn">Срок блокировки до {stamp(x.ban_expires_at)}</p>}
 </details>
}

export default function OvGuard({id,name,onChange,members,selectNode}){
 const {confirm,dialogProps}=useConfirmDialog()
 const {success,error}=useNotifications()
 const [saved,setSaved]=useState(null),[form,set]=useState(null),[events,setEvents]=useState([])
 const [busy,lock]=useState(false),[err,fail]=useState(''),[tick,retry]=useState(0)
 const [eventError,setEventError]=useState(''),[report,setReport]=useState('')
 const dirty=JSON.stringify(form)!==JSON.stringify(saved)
 useEffect(()=>onChange(dirty),[dirty,onChange])
 useEffect(()=>{
  let live=true
  fail('');setEventError('');setReport('');lock(true)
  Promise.allSettled([getBufferGuardSettings(id),getBufferGuardEvents(id)]).then(([g,e])=>{
   if(!live)return
   lock(false)
   if(g.status==='rejected'){fail(g.reason.message);return}
   setSaved(g.value);set(g.value)
   if(e.status==='rejected'){setEventError(e.reason.message);setEvents([])}
   else setEvents(e.value)
  })
  return ()=>{live=false}
 },[id,tick])
 if(err)return <section className="ov-card mt-4" role="alert"><header><h2>Настройки Buffer Guard недоступны</h2></header><div className="ov-pad"><p>{err}</p><p>Проверьте соединение с узлом «{name}» и повторите загрузку.</p></div><footer><Button onClick={()=>retry(tick+1)}>Повторить загрузку</Button></footer></section>
 if(!form)return <p>Загрузка Buffer Guard…</p>
 const valid=([k,,min,max])=>Number.isInteger(form[k])&&form[k]>=min&&form[k]<=max
 const rec=form.recommended_by_mode[form.mode]
 const patch=changes=>set({...form,...(changes.mode&&changes.mode!=='kill_restart_temp_ban'?{temp_ban_minutes:saved.temp_ban_minutes}:{}),...(changes.mode&&!changes.mode.includes('restart')?{escalate_after_seconds:saved.escalate_after_seconds}:{}),...changes})
 const save=async()=>{
  lock(true)
  try{const data=await putBufferGuardSettings(form);setSaved(data);set(data);success('Buffer Guard · настройки сохранены для узла «'+name+'»')}
  catch(e){error(e.message)}finally{lock(false)}
 }
 const refresh=async()=>{
  try{setEvents(await getBufferGuardEvents(id));setEventError('')}
  catch(e){setEventError(e.message)}
 }
 const scan=async()=>{
  lock(true);setReport('')
  try{
   const result=await scanBufferGuard(id)
   const failed=result.filter(x=>x.result==='failed')
   setReport(failed.length?'Не удалось прочитать журнал · '+failed.map(x=>x.unit).join(', ')+'. Проверено служб '+(result.length-failed.length)+' из '+result.length+'.':result.some(x=>x.threshold_exceeded)?'Порог достигнут. Действия не выполнялись.':'Проверка завершена. Порог не достигнут.')
   await refresh()
  }catch(e){setReport('Проверка не выполнена. '+e.message)}finally{lock(false)}
 }
 const simulate=async once=>{
  lock(true)
  try{
   await apiFetch('/openvpn-buffer-guard/demo',{method:'POST',body:JSON.stringify({node_id:id,once})})
   if(once==='journal')await scan()
   else retry(x=>x+1)
  }catch(e){error(e.message);lock(false)}
 }
 return <div className="ov-grid ov-guard">
  <section className="ov-card"><header><ShieldCheck/><div><h2>Защита буфера</h2><p>Только узел «{name}» · без синхронизации HA</p></div>
    <Switch aria-label="Включить Buffer Guard" checked={form.enabled} disabled={busy} onCheckedChange={v=>patch({enabled:v})}/></header>
   {members?.length>1&&<div className="ov-target"><Select value={String(id)} disabled={busy||dirty} onValueChange={v=>selectNode(Number(v))}>
    <SelectTrigger aria-label="Узел Buffer Guard"><SelectValue/></SelectTrigger><SelectContent>{members.map(m=><SelectItem key={m.node_id} value={String(m.node_id)}>{m.node_name} · {m.role==='primary'?'Основной':'Реплика'}</SelectItem>)}</SelectContent>
   </Select></div>}
   <div className="ov-pad"><strong>При превышении порога ENOBUFS</strong>
    <Select disabled={busy} value={form.mode} onValueChange={mode=>patch({mode})}>
     <SelectTrigger aria-label="Режим действий"><SelectValue/></SelectTrigger>
     <SelectContent>{Object.entries(modes).map(([k,v])=><SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
    </Select>
    <p>Если буфер переполняется, начните с уведомлений. Более строгие режимы могут прервать подключения.</p>
    <button className="ov-rec" disabled={busy||form.threshold_count===rec&&form.window_seconds===60} onClick={()=>patch({threshold_count:rec,window_seconds:60})}>Рекомендация · {rec} ошибок за 60 с {form.threshold_count===rec&&form.window_seconds===60?'✓':'→ Применить'}</button>
   </div>
   <div className="ov-fields">{fields.map(f=>{
    const [k,label,min,max]=f
    if(k==='temp_ban_minutes'&&form.mode!=='kill_restart_temp_ban'||k==='escalate_after_seconds'&&!form.mode.includes('restart'))return null
    return <label key={k}>{label}<Input type="number" disabled={busy} min={min} max={max} value={form[k]} onChange={e=>patch({[k]:e.target.value===''?'':Number(e.target.value)})}/>
    {!valid(f)&&<small role="alert">От {min} до {max}</small>}</label>
   })}</div>
   <fieldset className="ov-units"><legend>Проверять журналы служб</legend>
   {['antizapret-udp','antizapret-tcp','vpn-udp','vpn-tcp'].map(u=><label key={u}><input type="checkbox" checked={form.watch_units.includes(u)} disabled={busy} onChange={e=>patch({watch_units:e.target.checked?[...form.watch_units,u]:form.watch_units.filter(x=>x!==u)})}/>{u}</label>)}</fieldset>
   {!form.watch_units.length&&<p role="alert" className="ov-note">Выберите хотя бы одну службу.</p>}
   <p className="ov-note">Последнее сохранение · {saved.updated_at?stamp(saved.updated_at):"ещё не было"}</p>
   <footer><Button disabled={!dirty||busy||!fields.every(valid)||!form.watch_units.length} onClick={()=>form.enabled&&form.mode!=='notify'?confirm({title:'Изменить действия Buffer Guard?',description:<div className="ov-review"><strong>{name} · {modes[form.mode]}</strong><p>Порог · {form.threshold_count} ошибок за {form.window_seconds} с</p><p>{form.watch_units.join(' · ')}</p>{form.mode==='kill_restart_temp_ban'&&<p>Временная блокировка · {form.temp_ban_minutes} мин</p>}<small>При автоматической проверке подключения могут прерваться.</small></div>,confirmLabel:'Сохранить',destructive:true,onConfirm:save}):save()}>Сохранить</Button>
   <Button variant="outline" disabled={!dirty||busy} onClick={()=>set(saved)}>Сбросить</Button></footer>
  </section>
  <section className="ov-card"><header><History/><div><h2>События</h2><p>Ручная проверка не отключает клиентов</p></div></header>
   <div className="ov-pad"><Button variant="outline" disabled={busy||dirty} onClick={scan}><ScanLine size={16}/>Проверить сейчас</Button>{dirty&&<p>Для проверки сохраните или сбросьте изменения.</p>}</div>
   {report&&<p role="status" className="ov-note">{report}</p>}
   {eventError?<div role="alert" className="ov-pad"><p>{eventError}</p><Button variant="outline" disabled={busy} onClick={async()=>{lock(true);await refresh();lock(false)}}>Загрузить события заново</Button></div>:events.length?<div className="ov-events" key={events[0].id}>{events.map(x=><GuardEvent key={x.id} x={x}/>)}</div>:<p className="ov-note">Событий пока нет.</p>}
   <details className="ov-pad ov-samples"><summary>Демо · проверить ошибки</summary><p>Сбой имитируется один раз. Повторный запрос покажет обычные данные.</p>
    {Object.entries({settings:'Узел недоступен',events:'Ошибка загрузки событий',journal:'Ошибка чтения журнала'}).map(([k,label])=><Button key={k} variant="outline" size="sm" disabled={busy||dirty} onClick={()=>simulate(k)}>{label}</Button>)}
   </details>
  </section>
  <ConfirmDialogHost dialogProps={dialogProps}/>
 </div>
}
