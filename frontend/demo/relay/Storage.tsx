import {useState,useRef} from 'react'
import {Database,Clock,History,Globe,Image,Copy,Trash2,Check,HardDrive,AlertTriangle} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Checkbox} from '@/components/ui/checkbox'
import {Switch} from '@/components/ui/switch'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'

const categories=[
 ['Трафик','Графики и расход за период','#f88946'],
 ['Сессии VPN','История подключений','#6c9bf2'],
 ['Журнал действий','Действия администраторов','#b297eb'],
 ['Метрики узлов','Нагрузка VPN-серверов','#39b998'],
 ['Метрики панели','Нагрузка сервера панели','#d7ad58']
] as const
const profiles=[['Экономия',14,7],['Стандарт',30,14],['Долго',90,30]] as const
import {ChevronRight,Activity,CalendarClock,ArrowRight,Lightbulb,RefreshCw,Search} from 'lucide-react'
import {useAuth} from '@/context/AuthContext'

const day=86400000
const disk=40960,other=31232
const store={
 policy:{enabled:true,hours:24,days:[30,30,30,14,30],start:'03:00',limit:85,pressure:false,notify:true},
 buckets:[56,22,8,35,12].map((rate,i)=>Array.from({length:[32,32,31,16,31][i]},(_,day)=>rate+(day*7+i)%5)),
 photos:12, geo:{checked:false,updated:false,period:7,at:Date.now()-day*11},
 history:[
  {at:Date.now()-day,title:'Автоочистка',result:'Освобождено 132 МБ',actor:'Планировщик',type:'Очистка',failed:false},
  {at:Date.now()-2*day,title:'Проверка GeoIP',result:'Сервер обновлений не ответил. Локальная база осталась доступна.',actor:'Планировщик',type:'GeoIP',failed:true},
  {at:Date.now()-3*day,title:'Сроки хранения',result:'Выбран стандартный профиль',actor:'admin',type:'Настройки',failed:false}
 ]
}
const sum=(values:number[])=>values.reduce((a,b)=>a+b,0)
const size=(n:number)=>n>=1024?(n/1024).toLocaleString('ru-RU',{maximumFractionDigits:2})+' ГБ':n+' МБ'
const valid=(n:number|string,max:number)=>Number.isInteger(+n)&&+n>=1&&+n<=max
const date=(t:number)=>new Date(t).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
const initial=store.buckets.map(sum)
const stamp=(t:number)=>new Date(t).toLocaleDateString('ru-RU',{day:'2-digit',month:'2-digit',year:'numeric'})
// Synthetic daily measurements. A cleanup only changes today's point.
function sample(i:number,age:number){
 return age===0?sum(store.buckets[i]):Math.round(initial[i]*(1-.006*age-.042*Math.sin(age*.46+i)-.018*Math.cos(age*1.7)))
}
function Trend(){
 const [period,range]=useState(30),[index,select]=useState(-1),[cursor,hover]=useState<number|null>(null)
 const points=Array.from({length:period},(_,j)=>{
  const age=period-j-1
  const values=categories.map((_,i)=>sample(i,age))
  return {value:index<0?sum(values):values[index],at:Date.now()-day*age}
 })
 const max=Math.max(...points.map(p=>p.value),1)
 const path=points.map((p,j)=>[j*600/(period-1),148-p.value*139/max])
 const d='M'+path.map(pair=>pair.join(',')).join(' L')
 const j=cursor??period-1
 const diff=points[period-1].value-points[0].value
 return <section className="st-trend" style={{'--series':index<0?'var(--hot)':categories[index][2]} as React.CSSProperties}>
 <div className="st-line"><h2><Activity/>Динамика данных</h2><div className="st-picks">{[7,30,90].map(n=><button key={n} aria-pressed={period===n} onClick={()=>{range(n);hover(null)}}>{n} дн.</button>)}</div></div>
 <div className="st-line"><label>Категория<select aria-label="Категория графика" value={index} onChange={e=>select(+e.target.value)}><option value="-1">Все категории</option>{categories.map(([label],i)=><option value={i} key={label}>{label}</option>)}</select></label>
 <small>{diff<0?'−':'+'}{size(Math.abs(diff))} за {period} дн.</small></div>
 <div className="st-line"><b>{size(points[j].value)}</b><small>{stamp(points[j].at)}</small></div>
 <svg className="st-chart" viewBox="0 0 600 150" preserveAspectRatio="none" role="slider" aria-label="Объём по дням" aria-valuenow={j+1} aria-valuetext={stamp(points[j].at)+' '+size(points[j].value)} aria-valuemin={1} aria-valuemax={period} tabIndex={0}
 onPointerMove={e=>{const r=e.currentTarget.getBoundingClientRect();hover(Math.max(0,Math.min(period-1,Math.round((e.clientX-r.left)/r.width*(period-1)))))}}
 onPointerLeave={e=>{if(e.pointerType==='mouse')hover(null)}}
 onPointerDown={e=>{const r=e.currentTarget.getBoundingClientRect();hover(Math.max(0,Math.min(period-1,Math.round((e.clientX-r.left)/r.width*(period-1)))))}}
 onKeyDown={e=>{const next={ArrowLeft:j-1,ArrowRight:j+1,Home:0,End:period-1}[e.key];if(next!=null){e.preventDefault();hover(Math.max(0,Math.min(period-1,next)))}}}>
 <defs><linearGradient id="st-fill" x2="0" y2="1"><stop stopColor="var(--series)" stopOpacity=".29"/><stop offset="1" stopColor="var(--series)" stopOpacity=".015"/></linearGradient></defs>
 {[10,56,102,148].map(y=><path key={y} d={'M0 '+y+'h600'} stroke="hsl(var(--border))" strokeDasharray="4 5"/>)}
 <path d={d+' L600 148 H0 Z'} fill="url(#st-fill)"/><path d={d} stroke="var(--series)" strokeWidth="2.4" fill="none" vectorEffect="non-scaling-stroke"/>
 <path d={'M'+path[j][0]+' 0v148'} stroke="var(--series)" strokeDasharray="3 4"/><circle cx={path[j][0]} cy={path[j][1]} r="4" fill="var(--series)"/></svg>
 <div className="st-line"><small>{stamp(points[0].at)}</small><small>Сегодня</small></div>
 </section>
}

function Operations({active}:{active:boolean}){
 const [type,filter]=useState(''),[status,result]=useState(''),[term,search]=useState('')
 if(!active)return null
 const rows=store.history.filter(r=>(!type||type===r.type)&&(!status||status===(r.failed?'error':'ok'))&&[r.title,r.result,r.actor].join(' ').toLowerCase().includes(term.trim().toLowerCase()))
 return <section><div className="st-line"><h2><History/>История операций · {rows.length}</h2>
 {(type||status||term)&&<Button variant="outline" onClick={()=>{filter('');result('');search('')}}>Сбросить фильтры</Button>}</div>
 <div className="st-filters"><label>Поиск<span><Search size={16}/><input aria-label="Поиск операций" type="search" placeholder="Действие, причина или автор" value={term} onChange={e=>search(e.target.value)}/></span></label>
 <label>Тип операции<select aria-label="Тип операции" value={type} onChange={e=>filter(e.target.value)}><option value="">Все операции</option>{['Очистка','Настройки','GeoIP'].map(t=><option key={t}>{t}</option>)}</select></label>
 <label>Результат<select aria-label="Результат" value={status} onChange={e=>result(e.target.value)}><option value="">Все результаты</option><option value="error">Ошибки</option><option value="ok">Успешные</option></select></label></div>
 {!rows.length?<div className="st-empty" role="status"><Search size={20}/><b>Операций не найдено</b><small>Измените запрос или сбросьте фильтры.</small></div>:
 <div className="st-entry st-labels" aria-hidden="true"><span>Дата и время</span><span>Операция</span><span>Инициатор</span><span>Результат</span></div>}
 {rows.map((r,i)=><div className="st-entry" key={i}><small>{date(r.at)}</small><div><b>{r.title}</b><small>{r.result}</small></div><span className="st-actor">{r.actor}</span><span className={r.failed?'st-error':'st-ok'}>{r.failed?<><AlertTriangle size={16}/>Ошибка</>:<><Check size={16}/>Успешно</>}</span></div>)}
 </section>
}

function nextRun(start:string,hours:number){
 if(!start||!valid(hours,168))return 'Проверьте время'
 const [h,m]=start.split(':').map(Number)
 const time=new Date()
 time.setHours(h,m,0,0)
 while(time.getTime()<=Date.now())time.setTime(time.getTime()+hours*3600000)
 return date(time.getTime())
}

export function Storage({path}:{path?:string}){
 const locked=useHaReplicaReadonly()
 const {user}=useAuth()
 const [tab,go]=useState(0),[copy,setCopy]=useState('')
 const [draft,set]=useState(store.policy),[modal,open]=useState(''),[note,tell]=useState('')
 const [chosen,choose]=useState(categories.map(()=>true)),[age,period]=useState('')
 const [,refresh]=useState(0)
 const saved=store.policy,geo=store.geo
 const view=useRef<HTMLDivElement>(null)
 const [alert,signal]=useState('')
 function jump(target:string){
  go(1);tell('')
  requestAnimationFrame(()=>{
   const el=view.current?.querySelector<HTMLElement>(target)
   el?.focus({preventScroll:true})
   el?.scrollIntoView({block:'center'})
  })
 }
 function simulateFailure(){
  const reason='Недостаточно места для временных файлов. Записи не удалены.'
  store.history.unshift({at:Date.now(),title:'Автоочистка',type:'Очистка',failed:true,actor:'Планировщик',result:'Проверка сбоя · '+reason})
  signal(saved.notify?reason:'');if(saved.notify)requestAnimationFrame(()=>view.current?.querySelector('[role=alert]')?.scrollIntoView({block:'center'}))
  tell(saved.notify?'Сбой записан в историю.':'Сбой записан в историю. Уведомления выключены.')
  refresh(n=>n+1)
 }
 const dirty=JSON.stringify(draft)!==JSON.stringify(saved)
 useUnsavedGuard(dirty)
 const invalid=draft.days.some(n=>!valid(n,3650))||draft.enabled&&(!valid(draft.hours,168)||!draft.start||draft.pressure&&(!valid(draft.limit,100)||draft.limit<50))
 const totals=store.buckets.map(sum),total=sum(totals)
 const used=total+other,free=disk-used,percent=100*used/disk
 const growth=(total-sum(categories.map((_,i)=>sample(i,29))))/29
 const expired=store.buckets.map((row,i)=>invalid?0:sum(row.slice(+draft.days[i])))
 const estimate=sum(expired)
 const custom=age!==''
 const manual=store.buckets.map((row,i)=>chosen[i]&&(!custom||valid(+age,3650))?sum(row.slice(custom?+age:saved.days[i])):0)
 const amount=sum(manual)
 const shorter=categories.flatMap(([label],i)=>+draft.days[i]<saved.days[i]?[label+' · '+saved.days[i]+' → '+draft.days[i]+' дн.']:[])
 const suggestion=store.buckets.map((row,i)=>{
  const days=i===3?7:14
  return {i,days,extra:saved.days[i]>days?sum(row.slice(days,saved.days[i])):0}
 }).sort((a,b)=>b.extra-a.extra)[0]
 const last=store.history.find(r=>r.title==='Автоочистка')
  function patch(values:Partial<typeof draft>){set({...draft,...values});tell('')}
 function record(type:string,title:string,result:string){
  store.history.unshift({at:Date.now(),title,result,actor:user?.username||'admin',type,failed:false})
  tell(result);refresh(n=>n+1)
 }
 function save(){
  if(locked||invalid)return
  store.policy={...draft,hours:valid(draft.hours,168)?draft.hours:saved.hours,limit:valid(draft.limit,100)&&draft.limit>=50?draft.limit:saved.limit,start:draft.start||saved.start}
  set(store.policy)
  record('Настройки','Сроки и расписание',draft.days.map((n,i)=>categories[i][0]+' '+n+' дн.').join(', ')+' · '+(draft.enabled?'с '+draft.start+' каждые '+draft.hours+' ч':'автоочистка выключена'))
  open('')
 }
 function confirm(){
  if(locked)return
  if(modal==='save')return save()
  if(modal==='clean'&&!dirty&&amount){
   store.buckets=store.buckets.map((row,i)=>chosen[i]?row.slice(0,custom?+age:saved.days[i]):row)
   record('Очистка','Ручная очистка','Освобождено '+size(amount)+' · '+categories.flatMap(([label],i)=>manual[i]?[label+' ('+(custom?age:saved.days[i])+' дн.)']:[]).join(', '))
  }
  if(modal==='photos'&&store.photos){
   record('Очистка','Обращения и чеки','Удалено ссылок на фото · '+store.photos)
   store.photos=0
  }
  if(modal==='geo'){
   geo.updated=true;geo.at=Date.now()
   record('GeoIP','Обновление GeoIP','Обе локальные базы обновлены в демо.')
  }
  open('')
 }
 const title=modal==='geo'?'Обновить базы GeoIP?':modal==='photos'?'Удалить ссылки на фото?':modal==='clean'?'Очистить выбранные данные?':'Сократить сроки хранения?'
 const action=modal==='geo'?'Обновить базы':modal==='photos'?'Удалить ссылки':modal==='clean'?'Очистить данные':'Сохранить сроки'
 const tabs=['Обзор','Хранение и очистка','GeoIP','История']
 return <div className="st" ref={view}>
 <nav className="st-picks" aria-label="Хранение данных">{tabs.map((t,i)=><button key={t} aria-pressed={tab===i} onClick={()=>{go(i);tell('')}}>{t}{i===1&&dirty?' •':''}</button>)}</nav>
 {locked&&<p>Резервный узел · только просмотр</p>}
 {alert&&<div className="st-line st-alert st-failure" role="alert"><div><b>Демо · ошибка автоочистки</b><small>{alert}</small></div><Button variant="outline" onClick={()=>signal('')}>Закрыть</Button></div>}
 {note&&tab!==1&&<small role="status" className="st-notice"><Check size={16}/>{note}</small>}
 {tab===0&&<>
 <section className="st-disk">
 <div className="st-line"><h2><HardDrive/>Диск сервера панели</h2><small>Демо · расчётные объёмы</small></div>
 <div className="st-stats">
 <div><small>Занято из {size(disk)}</small><strong>{size(used)}</strong></div>
 <div><small>Свободно</small><strong>{size(free)}</strong></div>
 <div><small>Данные панели</small><strong>{size(total)}</strong></div>
 <div><small>До заполнения</small><strong>{growth>0?'≈ '+Math.ceil(free/growth)+' дн.':'Нет роста'}</strong></div>
 </div>
 <div className="st-bar"><i style={{flex:total,background:'var(--hot)'}}/><i style={{flex:other,background:'#7585a5'}}/><i style={{flex:free,background:'hsl(var(--muted))'}}/></div>
 <div className="st-line"><small>Панель · {size(total)}　 Прочее · {size(other)}</small><b>{percent.toFixed(1).replace('.',',')} % занято</b></div>
 {percent>=85&&<small className="st-alert"><AlertTriangle size={16}/>Свободно меньше 15 % диска. Проверьте сроки хранения и файлы вне панели.</small>}
 </section>
 <div className="st-grid st-overview"><Trend/><aside>
 <section><h2><Lightbulb/>Рекомендации</h2>
 {suggestion.extra>0?<><b>Ещё {size(suggestion.extra)} к очистке</b>
 <small>{categories[suggestion.i][0]} · сократите срок с {saved.days[suggestion.i]} до {suggestion.days} дн. Более ранняя история станет недоступна после очистки.</small>
 <Button disabled={locked||dirty} onClick={()=>{patch({days:saved.days.map((n,i)=>i===suggestion.i?suggestion.days:n)});jump('#days-'+suggestion.i)}}>Предпросмотр изменений <ArrowRight size={16}/></Button></>:<small>Сокращать сроки сейчас не требуется.</small>}
 <small>{dirty?'В разделе хранения есть несохранённые изменения.':'По сохранённым срокам можно удалить '+size(sum(store.buckets.map((r,i)=>sum(r.slice(saved.days[i])))))+'.'}</small>
 <Button variant="outline" onClick={()=>jump(dirty?'#days-0':'.st-check [role=checkbox]')}>Перейти к очистке</Button></section>
 <section><h2><Clock/>Прогноз заполнения</h2><small>{growth>0?'Рост данных панели за 30 дней · '+size(Math.round(growth))+' в день.':'За 30 дней объём не вырос.'} Прогноз предполагает неизменный объём остальных файлов и не учитывает будущие очистки.</small></section></aside></div>
 <section><div className="st-line"><h2><Database/>Данные панели</h2><b>{size(total)}</b></div>
 <div className="st-bar" aria-hidden="true">{categories.map(([label,,color],i)=><i key={label} style={{background:color,flex:totals[i]}}/>)}</div>
 <div className="st-legend">{categories.map(([label,,color],i)=><div key={label}><i style={{background:color}}/>{label}<b>{size(totals[i])}</b></div>)}</div>
 </section>
 </>}
 {tab===1&&<>
 <div className="st-grid"><div className="st-stack">
 <section>
 <div className="st-line"><h2><Database/>Сроки хранения</h2><div className="st-picks">{profiles.map(([label,days,metrics])=><button key={label} disabled={locked} aria-pressed={draft.days.slice(0,4).every((v,i)=>+v===(i===3?metrics:days))} onClick={()=>patch({days:[days,days,days,metrics,draft.days[4]]})}>{label}</button>)}</div></div>
 <small>От 1 до 3650 дней. Профиль меняет первые четыре срока. Метрики панели настраиваются отдельно.</small>
 <div className="st-table">
 <div className="st-row st-head"><span>Категория</span><span>Хранить</span><span>К очистке</span></div>
 {categories.map(([label,desc,color],i)=><div key={label} className="st-row">
 <label htmlFor={'days-'+i}><i style={{background:color}}/>{label}<small>{desc}</small></label>
 <div className="st-input"><input disabled={locked} type="number" aria-label={label+", дней"} id={'days-'+i} min={1} max={3650} aria-invalid={!valid(draft.days[i],3650)} value={draft.days[i]||""} onChange={e=>patch({days:draft.days.map((n,j)=>i===j?+e.target.value:n)})}/>дн.</div>
 <span>{invalid?'—':size(expired[i])}</span></div>)}
 </div>
 <div className="st-line"><small>По этим срокам можно освободить</small><b>{invalid?'—':size(estimate)}</b></div>
 </section><section>
 <div className="st-line"><h2><Clock/>Автоочистка</h2><Switch aria-label="Автоочистка" disabled={locked} checked={draft.enabled} onCheckedChange={enabled=>patch({enabled,hours:draft.hours||saved.hours,start:draft.start||saved.start,limit:draft.limit||saved.limit})}/></div>
 {draft.enabled&&<>
 <div className="st-line st-setting"><label htmlFor="st-start">Первый запуск · местное время</label><input id="st-start" type="time" value={draft.start} disabled={locked} onChange={e=>patch({start:e.target.value})}/></div>
  <div className="st-line st-interval"><label htmlFor="st-hours">Интервал проверки, 1–168 ч</label>
  <div className="st-hours-group"><div className="st-picks">{[6,12,24].map(hours=><button disabled={locked} key={hours} aria-pressed={+draft.hours===hours} onClick={()=>patch({hours})}>{hours} ч</button>)}</div>
  <div className="st-input"><input disabled={locked} id="st-hours" type="number" min={1} max={168} value={draft.hours||""} aria-invalid={!valid(draft.hours,168)} onChange={e=>patch({hours:+e.target.value})}/>ч</div></div></div>
 <div className="st-line">Очистка при заполнении диска<Switch aria-label="Очистка при заполнении диска" disabled={locked} checked={draft.pressure} onCheckedChange={pressure=>patch({pressure})}/></div>
 {draft.pressure&&<div className="st-line st-setting"><label htmlFor="st-limit">Порог заполнения, 50–100 %</label><div className="st-input"><input type="number" disabled={locked} id="st-limit" min={50} max={100} aria-invalid={!valid(draft.limit,100)||draft.limit<50} value={draft.limit||''} onChange={e=>patch({limit:+e.target.value})}/>%</div></div>}
 <div className="st-line">Уведомлять об ошибках в панели<Switch aria-label="Уведомлять об ошибках в панели" disabled={locked} checked={draft.notify} onCheckedChange={notify=>patch({notify})}/></div>
 <small>Следующий запуск · {nextRun(draft.start,draft.hours)}{draft.pressure&&percent>=draft.limit?' · Порог уже достигнут':''}</small>
 </>}
 <small>Последний запуск · {last?date(last.at)+' · '+(last.failed?'ошибка':last.result):'Нет данных'}. В демо нет фонового запуска и внешней отправки.</small>
 {draft.enabled&&<details className="st-sim"><summary><ChevronRight size={16}/>Проверить расписание в демо</summary>
 <small>{dirty?'Сначала сохраните настройки.':saved.pressure&&percent>=saved.limit?'Диск заполнен выше порога. Очистка затронет только устаревшие записи.':'По расписанию можно удалить '+size(estimate)+'.'}</small>
 <Button variant="outline" disabled={dirty||locked} onClick={simulateFailure}>Смоделировать ошибку</Button></details>}
 {dirty&&!invalid&&shorter.length>0&&<small className="st-alert"><AlertTriangle size={16}/>При следующей очистке часть истории станет недоступна.</small>}
 <div className="st-foot"><small role="status">{invalid?'Проверьте выделенные поля.':dirty?'Есть несохранённые изменения':note||'Настройки действуют до перезагрузки демо.'}</small>
 {dirty&&<Button variant="outline" onClick={()=>patch(saved)}>Отменить</Button>}<Button disabled={locked||invalid||!dirty} onClick={()=>shorter.length?open('save'):save()}>Сохранить сроки</Button></div>
 </section>
 </div><aside>

 <section><h2><Trash2/>Выборочная очистка</h2>
 <small>Разовая операция. Сроки автоматической очистки не изменятся.</small>
 <fieldset disabled={locked||dirty} className="st-stack st-choices">
 <legend>Выбрано категорий · {chosen.filter(Boolean).length} из {categories.length}</legend>
 {categories.map(([label],i)=><label key={label} className="st-check"><Checkbox aria-label={label} disabled={locked||dirty} checked={chosen[i]} onCheckedChange={checked=>choose(chosen.map((v,j)=>j===i?checked:v))}/>{label}<small>{chosen[i]?size(manual[i]):'—'}</small></label>)}
 <label>Удалить записи старше<select value={age} onChange={e=>period(e.target.value)}><option value="">По сохранённым срокам</option>{[1,7,14,30,60,90].map(n=><option key={n} value={n}>{n} дн.</option>)}</select></label>
 </fieldset>
 {dirty?<small>Сохраните или отмените изменения.</small>:custom&&chosen.some((v,i)=>v&&+age<saved.days[i])?<small className="st-alert">Период короче сохранённых сроков. Будет удалена и более свежая история.</small>:null}
 <Button variant="outline" disabled={locked||dirty||!amount} onClick={()=>open('clean')}>{!chosen.some(Boolean)?'Выберите категории':amount?'Освободить '+size(amount):'Нет данных для очистки'}</Button>
 <div className="st-line st-divider"><h2><Image/>Фото в обращениях и чеках</h2></div>
 <small>Ссылок в панели · {store.photos}. Оригиналы останутся в Telegram.</small>
 <Button variant="outline" disabled={locked||!store.photos} onClick={()=>open('photos')}>Удалить ссылки на фото</Button></section>
 </aside></div></>}
 {tab===2&&<div className="st-grid st-geo"><section>
 <div className="st-line"><h2><Globe/>Локальные базы GeoIP</h2><span className="st-ok"><Check size={16}/>Загружены</span></div>
 <small>Тестовые версии и размеры файлов. Запросы к серверу обновлений не выполняются.</small>
 {['City','ASN'].map((name,i)=><div className="st-line st-divider" key={name}><div><b>GeoLite2 {name}</b><small>{i?'Сети и провайдеры':'География подключений'}</small></div>
 <div><b>{size((i?8:62)+(geo.updated?1:0))}</b><small>Версия {new Date(geo.at).toISOString().slice(0,10).replaceAll('-','.')}</small></div></div>)}
 <div className="st-line st-divider"><small>Установлено · {stamp(geo.at)}</small>
 <Button variant="outline" disabled={locked} onClick={()=>{geo.checked=true;record('GeoIP','Проверка обновлений',geo.updated?'Установлены актуальные версии.':'Доступны обновления City и ASN.')}}><RefreshCw size={16}/>Проверить обновления</Button></div>
 {geo.checked&&(geo.updated?<small>Обновлений нет.</small>:<Button disabled={locked} onClick={()=>open('geo')}>Обновить обе базы</Button>)}
 </section><aside><section><h2><CalendarClock/>Автообновление</h2>
 <label>Частота обновления<select aria-label="Частота обновления GeoIP" disabled={locked} value={geo.period} onChange={e=>{geo.period=+e.target.value;record('GeoIP','Расписание GeoIP',geo.period?'Интервал обновления · '+geo.period+' дн.':'Автообновление отключено.')}}>
 <option value="0">Только вручную</option><option value="1">Ежедневно</option><option value="7">Каждую неделю</option><option value="30">Каждые 30 дней</option></select></label>
  {!!geo.period&&<div className="st-line"><small>Следующая проверка</small><b>{stamp(Date.now()+geo.period*day)}</b></div>}
 <small>Выбор сохраняется сразу до перезагрузки демо. Фоновые обновления отключены.</small>
 {path&&<div className="st-line st-divider"><div><small>Папка AntiZapret</small><code>{path}</code><small role="status">{copy}</small></div><Button variant="outline" aria-label="Копировать путь" onClick={async()=>{try{await navigator.clipboard.writeText(path);setCopy('Путь скопирован.')}catch{setCopy('Скопируйте путь вручную.')}}}><Copy size={16}/></Button></div>}</section>
 </aside></div>}
 <Operations active={tab===3}/>
 <Dialog open={!!modal} onOpenChange={v=>{if(!v)open('')}}><DialogContent className="st-dialog">
 <DialogHeader><DialogTitle>{title}</DialogTitle><DialogDescription>{modal==='geo'?'В демо изменятся версии City и ASN. Файлы на сервере останутся без изменений.':modal==='photos'?'Из панели исчезнут ссылки на фото из переписок и чеков. Оригиналы в Telegram сохранятся.':modal==='clean'?'В демо будет освобождено '+size(amount)+'. Вернуть записи можно только перезагрузкой демо.':'Сохранение меняет сроки. Записи будут удалены при следующей очистке.'}</DialogDescription></DialogHeader>
 {modal==='save'&&<div className="st-review">{shorter.map(t=><div key={t}>{t}</div>)}</div>}
 {modal==='clean'&&<div className="st-review"><b>Категорий к очистке · {manual.filter(n=>n>0).length}</b>{categories.map(([label],i)=>manual[i]>0&&<div key={label}>{label} · старше {age||saved.days[i]} дн. · {size(manual[i])}</div>)}</div>}
 <DialogFooter><Button variant="outline" onClick={()=>open('')}>Отменить</Button><Button variant={modal==='geo'?'default':'destructive'} onClick={confirm}>{action}</Button></DialogFooter>
 </DialogContent></Dialog></div>
}
