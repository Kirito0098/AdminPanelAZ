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
export default function OvGuard({id,name,onChange,members,selectNode}){
 const {confirm,dialogProps}=useConfirmDialog()
 const {success,error}=useNotifications()
 const [saved,setSaved]=useState(null),[form,set]=useState(null),[events,setEvents]=useState([])
 const [busy,lock]=useState(false),[err,fail]=useState(''),[tick,retry]=useState(0)
 const dirty=JSON.stringify(form)!==JSON.stringify(saved)
 useEffect(()=>onChange(dirty),[dirty,onChange])
 useEffect(()=>{
  let live=true
  fail('')
  Promise.all([getBufferGuardSettings(id),getBufferGuardEvents(id)]).then(([g,e])=>{
   if(live){setSaved(g);set(g);setEvents(e)}
  }).catch(e=>{if(live)fail(e.message)})
  return ()=>{live=false}
 },[id,tick])
 if(err)return <div role="alert">{err}<Button onClick={()=>retry(tick+1)}>Повторить</Button></div>
 if(!form)return <p>Загрузка Buffer Guard…</p>
 const valid=([k,,min,max])=>Number.isInteger(form[k])&&form[k]>=min&&form[k]<=max
 const rec=form.recommended_by_mode[form.mode]
 const patch=changes=>set({...form,...(changes.mode&&changes.mode!=='kill_restart_temp_ban'?{temp_ban_minutes:saved.temp_ban_minutes}:{}),...(changes.mode&&!changes.mode.includes('restart')?{escalate_after_seconds:saved.escalate_after_seconds}:{}),...changes})
 const save=async()=>{
  lock(true)
  try{const data=await putBufferGuardSettings(form);setSaved(data);set(data);success('Buffer Guard · настройки сохранены для узла «'+name+'»')}
  catch(e){error(e.message)}finally{lock(false)}
 }
 const scan=async()=>{
  lock(true)
  try{
   const result=await scanBufferGuard(id)
   setEvents(await getBufferGuardEvents(id))
   success(result.some(x=>x.threshold_exceeded)?'Порог достигнут. Действия не выполнялись.':'Проверка завершена. Порог не достигнут.')
  }catch(e){error(e.message)}finally{lock(false)}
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
   <footer><Button disabled={!dirty||busy||!fields.every(valid)||!form.watch_units.length} onClick={()=>form.enabled&&form.mode!=='notify'?confirm({title:'Изменить действия Buffer Guard?',description:name+' · '+modes[form.mode]+'. При достижении порога подключения могут прерваться.',confirmLabel:'Сохранить',destructive:true,onConfirm:save}):save()}>Сохранить</Button>
   <Button variant="outline" disabled={!dirty||busy} onClick={()=>set(saved)}>Сбросить</Button></footer>
  </section>
  <section className="ov-card"><header><History/><div><h2>События</h2><p>Ручная проверка не отключает клиентов</p></div></header>
   <div className="ov-pad"><Button variant="outline" disabled={busy||dirty} onClick={scan}><ScanLine size={16}/>Проверить сейчас</Button>{dirty&&<p>Для проверки сохраните или сбросьте изменения.</p>}</div>
   {!events.length&&<p className="ov-note">Событий пока нет.</p>}
   <div className="ov-events">{events.map(x=><details key={x.id}>
    <summary><span><strong>{x.unit}</strong><p>{new Date(x.created_at).toLocaleString('ru-RU')} · {x.manual?'Вручную':'Автоматически'}</p></span><b className={x.result==='ok'?'ov-ok':'ov-warn'}>{x.error_count} за {x.window_seconds} с</b></summary>
    <p>{x.result==='ok'?'Ниже порога':'Порог достигнут'} · {x.manual?'Без действий':modes[x.mode]} {x.common_name&&' · '+x.common_name+' · '+x.real_address}</p></details>)}</div>
  </section>
  <ConfirmDialogHost dialogProps={dialogProps}/>
 </div>
}
