// Standalone demo only. Session-local history follows the VPN node across navigation.
import {useState,useSyncExternalStore} from 'react'
import {CalendarClock,History,RefreshCw,CheckCircle2,AlertCircle} from 'lucide-react'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {Button} from '@/components/ui/button'

type Run={at:number,trigger:string,state:'ok'|'failed'|'running',detail:string}
const logs=new Map<number,Run[]>()
const listeners=new Set<()=>void>()
const subscribe=(fn:()=>void)=>{listeners.add(fn);return ()=>{listeners.delete(fn)}}
const day=86400000
const stamp=(at:number)=>new Date(at).toISOString().slice(11,16)
function runs(id:number){
 if(!logs.has(id)){
  const now=Date.now()
  const scheduled=Math.floor(now/day)*day+(id===1?197:163)*60000
  const last=scheduled>now?scheduled-day:scheduled
  logs.set(id,[
   {at:last,trigger:'По расписанию',state:'ok',detail:'Списки обновлены, правила применены.'},
   {at:last-day+12*60000,trigger:'Повторный запуск',state:'ok',detail:'Соединение восстановлено. Списки обновлены.'},
   {at:last-day-48*60000,trigger:'По расписанию',state:'failed',detail:'Источник не ответил. Повтор через час.'},
   {at:last-2*day-16*60000,trigger:'По расписанию',state:'ok',detail:'Изменений в списках нет.'}
  ])
 }
 return logs.get(id)!
}
function publish(id:number,items:Run[]){
 logs.set(id,items)
 listeners.forEach(fn=>fn())
}
function runNow(id:number){
 const previous=runs(id)
 if(previous[0].state==='running')return
 const entry:Run={at:Date.now(),trigger:'Вручную',state:'running',detail:'Загрузка списков и обновление правил…'}
 publish(id,[entry,...previous])
 setTimeout(()=>publish(id,[{...entry,at:Date.now(),state:'ok',detail:'Списки обновлены, правила применены.'},...previous]),1800)
}
export default function AzUpdates({id,name,disabled,blocked}){
 const [open,setOpen]=useState(false)
 const history=useSyncExternalStore(subscribe,()=>runs(id))
 const busy=history[0].state==='running'
 const last=history.find(r=>r.state==='ok')!
 const today=Math.floor(Date.now()/day)*day
 const next=history.some(r=>r.at>=today&&r.trigger==='По расписанию')||Date.now()>=today+4*3600000?'Завтра':'Сегодня'
 const date=(at:number)=>at>=today?'Сегодня':at>=today-day?'Вчера':new Date(at).toLocaleDateString('ru-RU',{timeZone:'UTC'})
 return <section className="az-updates" aria-label="Автоматическое обновление">
  <div className="azu-name"><CalendarClock size={19}/><div><strong>Автообновление списков</strong>
    <span aria-live="polite" className="azu-state">{busy?'Обновляем списки…':history[0].trigger==='Вручную'?'Обновлено вручную · таймер включён':'Таймер включён'}</span></div></div>
  <div className="azu-time"><span>Последнее успешное</span><strong>{date(last.at)}, {stamp(last.at)}</strong></div>
  <div className="azu-time"><span>Следующий запуск · UTC</span><strong>{next}, 02:00–04:00</strong></div>
  <div className="azu-actions">
   <Button size="sm" variant="outline" disabled={busy||disabled||blocked} onClick={()=>runNow(id)}><RefreshCw size={15} className={busy?'animate-spin':''}/>{busy?'Обновление…':'Обновить сейчас'}</Button>
   <Button size="sm" variant="ghost" aria-label="Журнал обновлений" onClick={()=>setOpen(true)}><History size={16}/>Журнал</Button>
  </div>
  {blocked&&<small>Перед запуском примените изменения или сбросьте черновик.</small>}
  <Dialog open={open} onOpenChange={setOpen}>
   <DialogContent className="azu-dialog">
    <DialogHeader className="azu-heading"><DialogTitle>Журнал обновлений</DialogTitle>
     <DialogDescription>{name} · Время узла в UTC · Демо</DialogDescription>
    </DialogHeader>
    <ol>{history.map(r=>{
     const Icon=r.state==='running'?RefreshCw:r.state==='ok'?CheckCircle2:AlertCircle
     return <li key={r.at} data-result={r.state}><Icon size={17}/><div>
      <strong>{r.trigger} · {r.state==='running'?'В работе':r.state==='ok'?'Успешно':'Ошибка'}</strong>
      <span>{r.detail}</span></div><time>{date(r.at)}<br/>{stamp(r.at)}</time></li>
    })}</ol>
    <p>AntiZapret-VPN запускает обновление раз в сутки с 02:00 до 04:00 по времени узла. Ручной запуск не меняет расписание. В демо ночные запуски показаны для примера.</p>
   </DialogContent>
  </Dialog>
 </section>
}
