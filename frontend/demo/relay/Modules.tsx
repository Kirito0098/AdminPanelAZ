import {Advice,Compare,Metrics,Relations,categories,risk,risks} from './ModuleInsights'
import {useAuth} from '@/context/AuthContext'
import {History,Bookmark,Columns2} from 'lucide-react'
import {useEffect,useState} from 'react'
import {Search,SlidersHorizontal,LockKeyhole,ArrowRight,ChevronRight,RefreshCw,Layers,Activity,Power,Check,Undo2,X,Leaf,House,Building2} from 'lucide-react'
import {getFeatureToggles,updateFeatureToggles} from '@/api/client'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {Switch} from '@/components/ui/switch'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'

const protocols=['openvpn','wireguard','amneziawg','awg2']
const dependencies={user_messaging:['telegram','user_provisioning'],user_provisioning:['user_management']}
const impact={high:'Высокая',medium:'Средняя',low:'Низкая',minimal:'Минимальная'}
const profiles={
 panel_only:[Leaf,'Отдельный сервер панели. Минимум фоновых задач.'],
 home:[House,'Для семьи и личного VPN. Опрос узлов и мониторинг.'],
 commercial:[Building2,'Для работы с абонентами, лимитами и порталом.']
}
// Demo state survives tab navigation but resets on a full page reload.
const session={original:null,lastPreset:'',alias:'',base:'',locked:false,restart:false,grace:0,ram:358,load:10,before:null,running:null,history:[],custom:[]}
const workers={traffic_collector:'сбор трафика',node_health:'опрос узлов',resource_metrics:'метрики узлов',panel_resource_metrics:'метрики панели',cidr_scheduler:'планировщик CIDR',cert_sync:'синхронизация сертификатов',resource_monitor:'мониторинг нагрузки'}
const bg=x=>x.group==='background'
const hints=x=>x.key==='traffic_sync'?'Остановится сбор статистики. Блокировки за превышение лимита трафика будут сняты.':x.disable_hint||x.description
const states=items=>Object.fromEntries(items.map(x=>[x.key,x.enabled]))
function expandChanges(source,updates){
 const next={...source,...updates}
 function enable(k){next[k]=true;for(const dep of dependencies[k]||[])enable(dep)}
 for(const k of Object.keys(updates))if(updates[k])enable(k)
 if(!next.user_management)next.user_provisioning=false
 if(!next.telegram||!next.user_provisioning)next.user_messaging=false
 return next
}
export default function Modules(){
 const {user}=useAuth()
 const [fold,collapse]=useState([]),[focus,inspect]=useState(''),[title,titleSet]=useState(''),[target,choose]=useState(null)
 const {refresh}=useFeatureModules()
 const [data,load]=useState(null),[saved,save]=useState({}),[draft,set]=useState({})
 const [group,select]=useState('all'),[query,search]=useState(''),[filter,limit]=useState('all'),[scope,kind]=useState('all')
 const [modal,open]=useState(''),[busy,wait]=useState(false),[notice,tell]=useState(''),[error,fail]=useState('')
 async function fetchItems(){
  wait(true);fail('')
  try{
   const res=await getFeatureToggles()
   const values=states(res.items)
   if(!session.running)session.running={...values}
   if(!session.original)session.original={values:{...values},title:'Исходные настройки демо',grace:0,base:'',locked:false,actor:'demo'}
   save(values);set(values);load(res)
   if(data){inspect('');open('');tell('Список функций обновлён.')}
  }catch{fail(data?'Не удалось обновить список. Текущие настройки и черновик не изменились.':'Не удалось загрузить список функций.')}
  finally{wait(false)}
 }
 useEffect(()=>{void fetchItems()},[])
 const items=data?.items||[],presets=data?.presets||{}
 const differs=values=>items.filter(x=>values[x.key]!==saved[x.key])
 const edits=differs(draft)
 useUnsavedGuard(!!edits.length)
 if(!data)return <div className="fm"><section className="fm-empty" role="status">{error?<>{error}<Button onClick={fetchItems}>Повторить загрузку</Button></>:<><RefreshCw className="animate-spin" size={16}/>Загружаем функции…</>}</section></div>
 const byKey=Object.fromEntries(items.map(x=>[x.key,x]))
 const label=k=>byKey[k]?.label||k
 const required=session.locked?presets[session.base].required:[]
 const snapshot=modal==='restore'?target:null
 const scenario=presets[modal]
 const presetPlan=meta=>expandChanges(saved,{...Object.fromEntries(meta.required.map(k=>[k,true])),...meta.toggles})
 const resetKey=session.base||session.lastPreset
 const resetValues=resetKey?presetPlan(presets[resetKey]):session.original.values
 const canReset=items.some(x=>draft[x.key]!==resetValues[x.key]||saved[x.key]!==resetValues[x.key])||session.base!==resetKey||!!session.alias
 const plan=snapshot?expandChanges(saved,snapshot.values):scenario?presetPlan(scenario):draft
 const conflict=snapshot&&(required.some(k=>!plan[k])?'Сначала снимите ограничения коммерческого сценария.':!protocols.some(k=>plan[k])||!plan.clients_page&&!plan.user_provisioning?'Набор не содержит обязательных функций.':'')
 const blocked=!!conflict
 const changes=differs(plan),off=changes.filter(x=>!plan[x.key])
 const grace=snapshot?snapshot.grace:scenario?scenario.settings.inactive_user_grace_period_months:session.grace
 const customized=session.base&&Object.entries(presets[session.base].toggles).some(([k,v])=>v!==saved[k])
 const name=session.alias||(session.base?(customized?'Свой набор · '+presets[session.base].label:presets[session.base].label):'Свой набор')
 const count=items.filter(x=>draft[x.key]).length
 const core=['clients_page','user_provisioning']
 function reason(k){
  if(required.includes(k))return 'Обязательно для коммерческого сценария'
  if(!draft[k])return ''
  if(protocols.includes(k)&&protocols.filter(x=>draft[x]).length===1)return 'Оставьте хотя бы один VPN-протокол'
  if((core.includes(k)||k==='user_management')&&!(k==='clients_page'?draft.user_provisioning:draft.clients_page))return 'Сначала включите «Клиенты» или «Абоненты»'
  return ''
 }
 function showSummary(){
  inspect('')
  requestAnimationFrame(()=>document.querySelector('.fm aside')?.scrollIntoView({block:'start'}))
 }
 function jump(k){
  clear();collapse([]);inspect(k)
  requestAnimationFrame(()=>document.querySelector('[data-key="'+k+'"]')?.scrollIntoView({block:'center'}))
 }
 function log(action,next=saved){
  session.history.unshift({title:action,actor:user?.username||'admin',at:new Date().toLocaleString('ru-RU'),values:{...saved},grace:session.grace,alias:session.alias,base:session.base,locked:session.locked,after:{...next}})
 }
 function preview(entry){choose(entry);open('restore')}
 function toggle(k,value){
  if(reason(k))return
  const next=expandChanges(draft,{[k]:value})
  const linked=items.filter(x=>x.key!==k&&next[x.key]!==draft[x.key])
  tell(differs(next).length&&linked.length?'Связанные изменения · '+linked.map(x=>x.label).join(', '):'')
  inspect('');set(next)
 }
 function reset(){set(saved);inspect('');tell('');clear()}
 function dismiss(){if(!busy){open('');fail('')}}
 async function apply(){
  if(modal==='saveSet'){
   session.custom.push({title:title.trim(),values:{...draft},grace:session.grace})
   titleSet('');tell('Сценарий сохранён до перезагрузки страницы.');dismiss();return
  }
  if(blocked||busy)return
  if(modal==='reload')return fetchItems()
  if(modal==='done'){
   session.running={...saved};session.restart=false
   tell('Перезапуск отмечен как выполненный.');dismiss();return
  }
  if(modal==='unlock'){log('Сняты ограничения');session.locked=false;session.base='';session.alias='';tell('Ограничения сняты. Функции не изменились.');dismiss();return}
  if(modal==='restart'){
   const enabled=items.filter(x=>bg(x)&&saved[x.key]).length
   session.before={ram:session.ram,load:session.load}
   session.running={...saved}
   session.ram=session.base&&!customized?358+presets[session.base].panel_mb_delta:320+enabled*2
   session.load=Math.max(5,Math.round(enabled/2))
   session.restart=false;tell('Перезапуск завершён в демо.');dismiss();return
  }
  wait(true);fail('')
  try{
   const res=await updateFeatureToggles(Object.fromEntries(changes.map(x=>[x.key,plan[x.key]])))
   const next=states(res.items)
   log(snapshot?(snapshot.actor?'Восстановление настроек':'Свой сценарий · '+snapshot.title):scenario?'Сценарий · '+scenario.label:'Настройка функций',next)
   session.alias=snapshot?(snapshot.actor?snapshot.alias:snapshot.title):''
   if(snapshot){
    session.base=snapshot.base??(session.locked?session.base:'')
    session.locked=snapshot.locked??session.locked
    session.grace=grace
   }
   if(scenario){session.lastPreset=modal;session.base=modal;session.locked=!!scenario.required.length;session.grace=grace}

   session.restart=true
   set(next);save(next);inspect('');clear();await refresh()
   tell('Изменения сохранены в демо.');open('');limit('all')
  }catch{fail('Изменения не сохранены. Повторите попытку.')}finally{wait(false)}
 }
 const family=k=>presets.commercial.toggles[k]||presets.commercial.required.includes(k)?presets.home.toggles[k]===false?'commercial':'shared':presets.home.toggles[k]?'home':'shared'
 const visible=items.filter(x=>{
  const k=x.key
  if(group!=='all'&&bg(x)!==(group==='background'))return false
  if(scope!=='all'&&family(k)!==scope)return false
  if(filter==='changes'&&draft[k]===saved[k]||filter==='on'&&!draft[k]||filter==='off'&&draft[k]||Object.hasOwn(impact,filter)&&x.resource_impact_level!==filter||filter==='locked'&&!reason(k))return false
  const text=[k,x.label,x.description,x.env_key,x.disable_hint,impact[x.resource_impact_level],k==='user_messaging'?'сообщения':'',k==='openvpn'?'dns':''].join(' ').toLowerCase()
  return query.toLowerCase().trim().split(/\s+/).every(word=>text.includes(word))
 })
 function clear(){collapse([]);search('');select('all');kind('all');limit('all')}
 const pages={reload:'Обновить список функций?',done:'Панель уже перезапущена?',history:'История изменений',compare:'Сравнение сценариев',saveSet:'Сохранить свой сценарий',restore:'Проверить набор · '+target?.title}
 const profileTitle=pages[modal]||(modal==='profiles'?'Сценарии нагрузки':modal==='restart'?'Перезапустить панель?':modal==='unlock'?'Снять ограничения?':scenario?scenario.label:'Проверка изменений')
 const affected=off.filter(x=>x.settings_tabs?.length||!bg(x)&&(x.key==='clients_page'||x.frontend_paths?.length))
 const overview=<>
 {off.some(x=>x.key==='traffic_sync')&&<p className="fm-alert">Проверьте лимиты трафика. Возврат настроек не восстановит автоматически уже снятые блокировки.</p>}
 {affected.length>0&&<div className="fm-alert">Исчезнут из меню или настроек · {affected.map(x=>x.label).join(', ')}{off.some(x=>x.key==='openvpn')?', DNS':''}</div>}
 {risks.map((text,i)=>{
 const list=changes.filter(x=>risk(x.key)===i)
 return list.length>0&&<div className="fm-diff" data-risk={i} key={text}><b>{text} · {list.length}</b>{list.map(x=><div key={x.key}><span>{plan[x.key]?'Включится':'Отключится'} · {x.label}</span><small>{plan[x.key]?x.description:hints(x)}</small></div>)}</div>
 })}
 </>
 const filtered=categories.map(c=>({...c,list:c.keys.map(k=>byKey[k]).filter(x=>visible.includes(x))})).filter(c=>c.list.length)
 const compact=modal==='profiles'||modal==='compare'||modal==='history'
 const duplicate=[...Object.values(presets),...session.custom].some(x=>(x.title||x.label).toLowerCase()===title.trim().toLowerCase())
 return <div className="fm">
 <section className="fm-head"><div className="fm-title"><SlidersHorizontal/><div><small>Сценарий нагрузки</small><h2>{name}{session.locked&&<LockKeyhole size={15}/>}</h2>{session.locked&&<button className="fm-link" onClick={()=>open('unlock')}>Снять ограничения</button>}</div></div>
 <div><small>Включено {edits.length?'в черновике':''}</small><b>{count} из {items.length}</b><progress value={count} max={items.length}/></div>
 <div><small>Память · пример в демо</small><b>Панель {session.ram} МБ · VPN 53 МБ</b></div>
 <Button variant="outline" onClick={()=>open('profiles')}>Выбрать сценарий <ChevronRight size={15}/></Button></section>
 {session.restart&&<div className="fm-banner"><RefreshCw size={17}/><div><b>Нужен перезапуск панели</b><small>Меню обновлено. Фоновые процессы подхватят изменения после перезапуска.</small></div><Button variant="outline" onClick={()=>open('restart')}>Перезапустить</Button><Button variant="outline" onClick={()=>open('done')}>Перезапуск выполнен</Button></div>}
 <div className="fm-actions">
 <button className="fm-refresh" onClick={()=>{open('reload');if(!edits.length)void fetchItems()}}><RefreshCw/>Обновить</button>
 {canReset&&<button className="fm-reset" onClick={()=>resetKey?open(resetKey):preview(session.original)}><Undo2/>{resetKey?'Вернуть сценарий «'+presets[resetKey].label+'»':'Вернуть исходные настройки'}</button>}
 <button onClick={()=>open('compare')}><Columns2/>Сравнить сценарии</button>
 <button onClick={()=>open('saveSet')}><Bookmark/>Сохранить свой</button>
 <button onClick={()=>open('history')}><History/>История · {session.history.length}</button>
 <button className="fm-mobile" onClick={showSummary}><Activity/>{edits.length?'Изменения':'Ресурсы'} и советы</button>
 </div>
 <div className="fm-body"><section className="fm-list">
 <div className="fm-tools"><div className="fm-tabs">{[['all','Все'],['app','Разделы'],['background','Фоновые задачи']].map(([k,t])=><button key={k} aria-pressed={group===k} onClick={()=>{select(k);collapse([])}}>{t} <span>{items.filter(x=>k==='all'||bg(x)===(k==='background')).length}</span></button>)}</div>
 <div className="fm-search"><label><Search size={16}/><input aria-label="Поиск функций" placeholder="Название, действие или ключ" value={query} onChange={e=>{collapse([]);search(e.target.value)}}/>{query&&<button aria-label="Очистить поиск" onClick={()=>search('')}><X size={15}/></button>}</label>
 <select aria-label="Состояние и нагрузка" value={filter} onChange={e=>{limit(e.target.value);collapse([])}}>{Object.entries({all:'Все состояния',on:'Включены',off:'Выключены',changes:'Изменены · '+edits.length,...Object.fromEntries(Object.entries(impact).map(([id,t])=>[id,t+' нагрузка'])),locked:'Заблокированы'}).map(([k,t])=><option value={k} key={k}>{t}</option>)}</select>
 <select aria-label="Назначение" value={scope} onChange={e=>{kind(e.target.value);collapse([])}}><option value="all">Все сценарии</option><option value="shared">Общее</option><option value="home">Домашнее</option><option value="commercial">Коммерческое</option></select></div></div>
 {!visible.length&&<div className="fm-empty">Нет подходящих функций <Button variant="outline" onClick={clear}>Сбросить фильтры</Button></div>}
 {visible.length>0&&<div className="fm-fold"><small>Найдено · {visible.length}</small><button onClick={()=>collapse([])}>Развернуть всё</button><button onClick={()=>collapse(categories.map(c=>c.title))}>Свернуть всё</button></div>}
 {filtered.map(({title,list})=>{
 const closed=fold.includes(title)
 return <div key={title}><h3><button aria-expanded={!closed} onClick={()=>collapse(closed?fold.filter(t=>t!==title):[...fold,title])}><ChevronRight size={15}/>{title}<span>{list.filter(x=>draft[x.key]).length} из {list.length}</span></button></h3>
 {!closed&&<> {list.map(x=>{const k=x.key,changed=saved[k]!==draft[k],hint=reason(k)
 return <div className="fm-row" key={k} data-edited={changed} data-key={k}>
 <div><button className="fm-name" aria-expanded={focus===k} aria-controls={focus===k?'fm-details-'+k:undefined} onClick={e=>{
  const row=e.currentTarget.closest('.fm-row')
  inspect(focus===k?'':k)
  if(focus!==k)requestAnimationFrame(()=>row?.scrollIntoView({block:'nearest'}))
 }}><ChevronRight size={14}/>{x.label}{hint&&<LockKeyhole size={13}/>}</button>
 <small>{hint||(!draft[k]&&changed?hints(x):x.description)}</small></div>
 <span className="fm-load" data-level={x.resource_impact_level} title="Нагрузка на панель"><i/>{impact[x.resource_impact_level]}</span>
 <Switch aria-label={x.label} checked={draft[k]} disabled={!!hint} onCheckedChange={v=>toggle(k,v)}/>{focus===k&&<div id={'fm-details-'+k} className="fm-inline"><Relations item={x} dependencies={dependencies} values={draft} label={label} jump={jump} hint={hints(x)}/></div>}</div>})}</>}</div>})}
 </section>
 <aside><button className="fm-mobile fm-link" onClick={()=>document.querySelector('.fm-tools')?.scrollIntoView({block:'start'})}>К списку функций</button>
 {!edits.length&&<Metrics session={session} values={saved} items={items}/>}
 {edits.length>0&&<section><h2><Power size={16}/>Изменения · {edits.length}</h2>
 <>{edits.map(x=><div className="fm-change" key={x.key}><div><b>{x.label}</b><small>{draft[x.key]?'Включится':'Отключится'}</small></div><button aria-label={'Вернуть · '+x.label} disabled={!!reason(x.key)} onClick={()=>toggle(x.key,saved[x.key])}><Undo2 size={15}/></button></div>)}<button className="fm-link" onClick={()=>{clear();limit('changes');document.querySelector('.fm-tools')?.scrollIntoView({block:'start'})}}>Все изменения <ArrowRight size={14}/></button></>

 </section>}
 <Advice context={data.context} values={draft} jump={jump}/>
 {!edits.length&&<section><h2><Layers size={17}/>Нагрузка по функциям</h2>{Object.entries(impact).map(([k,t])=><button className="fm-level" key={k} onClick={()=>{clear();limit(k);document.querySelector('.fm-tools')?.scrollIntoView({block:'start'})}}><i data-level={k}/>{t}<b>{items.filter(x=>x.resource_impact_level===k&&draft[x.key]).length}</b></button>)}</section>}
 </aside></div>
 <footer data-pending={!!edits.length||!!notice}><div aria-live="polite">{notice||(edits.length?'Изменено функций · '+edits.length:'Демо · настройки действуют до перезагрузки')}</div>
 {edits.length>0&&<Button variant="outline" onClick={reset}>Отменить</Button>}<Button disabled={!edits.length} onClick={()=>open('review')}>Проверить изменения</Button></footer>
 <Dialog open={!!modal} onOpenChange={v=>{if(!v)dismiss()}}><DialogContent className={'fm-dialog'+(modal==='compare'?' fm-wide':'')}>
 <DialogHeader><DialogTitle>{profileTitle}</DialogTitle><DialogDescription>{modal==='reload'?(busy?'Загружаем функции…':edits.length?'Несохранённых изменений · '+edits.length+'. Они будут сброшены только после успешной загрузки.':'Загрузить сохранённые настройки заново.'):modal==='done'?'Подтвердите, если перезапустили панель другим способом. Напоминание исчезнет, повторного перезапуска не будет.':modal==='history'?'Изменения за сеанс. Восстановление вернёт настройки до выбранного действия.':modal==='saveSet'?'Сохранится текущий выбор функций, включая черновик. Набор доступен до перезагрузки.':modal==='compare'?'Сравните состав и выберите сценарий для предварительного просмотра.':modal==='profiles'?'Выберите набор для сравнения с сохранёнными настройками.':modal==='restart'?'При перезапуске панель будет недоступна несколько секунд. Активные фоновые задачи прервутся. В демо это имитация.':modal==='unlock'?'Семь обязательных функций можно будет отключать. Их текущее состояние сохранится.':'Изменения затронут всю панель. В демо команды сервера отключены.'}</DialogDescription></DialogHeader>
 {modal==='saveSet'?<label>Название сценария<input className="fm-input" maxLength={45} value={title} onChange={e=>titleSet(e.target.value)} placeholder="Например, Основной сервер"/>{duplicate&&<small>Выберите другое название.</small>}</label>
 :modal==='compare'?<Compare presets={presets} items={items} pick={open}/>
 :modal==='history'?<div className="fm-scroll">{!session.history.length&&<small>Изменений пока нет.</small>}{session.history.map((entry,i)=><div className="fm-log" key={i}><b>{entry.title}</b><small>{entry.at} · {entry.actor}</small>
 {items.filter(x=>entry.values[x.key]!==entry.after[x.key]).map(x=><small key={x.key}>{entry.after[x.key]?'Включено':'Отключено'} · {x.label}</small>)}
 <button className="fm-link" onClick={()=>preview(entry)}><Undo2 size={14}/>Вернуть прежние настройки</button></div>)}</div>
 :modal==='profiles'?<>{Object.entries(profiles).map(([k,[Icon,desc]])=><button key={k} className="fm-preset" onClick={()=>open(k)}><Icon size={20}/><div><b>{presets[k].label} {session.base===k&&'· текущий'}</b><small>{desc}</small><small>Память от {presets[k].recommended_ram_gb} ГБ · {differs(presetPlan(presets[k])).length} изм.</small></div><ChevronRight size={16}/></button>)}{session.custom.map(entry=><button key={entry.title} className="fm-preset" onClick={()=>preview(entry)}><Bookmark size={18}/>{entry.title}<ChevronRight size={15}/></button>)}<button className="fm-link" onClick={()=>open('compare')}>Сравнить сценарии</button></>:modal==='review'||scenario||snapshot?<div className="fm-scroll">
 {snapshot&&<>{blocked&&<p role="alert">{conflict}</p>}{edits.length>0&&<p>Черновик будет заменён.</p>}<p>Хранение после истечения доступа · {grace?grace+' мес.':'выключено'}</p>{snapshot.locked!==undefined&&<p>Ограничения коммерческого сценария · {snapshot.locked?'включены':'сняты'}</p>}</>}
 {scenario&&<>{!!edits.length&&<p className="fm-alert">При применении сценария текущий черновик будет заменён.</p>}
 <p>Память панели после перезапуска · около {358+scenario.panel_mb_delta} МБ в демо. VPN · 53 МБ.</p>
 {scenario.workers_disabled.length>0&&<p>Остановятся фоновые процессы · {scenario.workers_disabled.map(k=>workers[k]).join(', ')}.</p>}
 <p>Хранение конфигураций после истечения доступа · {session.grace!==grace&&((session.grace?session.grace+' мес.':'выключено')+' → ')}{grace?grace+' мес.':'выключено'}</p>
 {!!scenario.required.length&&<p>Обязательные функции · {scenario.required.map(label).join(', ')}</p>}
 {session.locked&&!scenario.required.length&&<p>Ограничения коммерческого сценария будут сняты.</p>}
 {saved.user_messaging&&!plan.user_messaging&&<p className="fm-alert">«Обращения» зависят от Telegram и «Абонентов». Демо добавило их отключение в план.</p>}</>}
 {!changes.length&&<small>Состав функций совпадает.</small>}{overview}</div>:null}
 {error&&<p role="alert">{error}</p>}
 <DialogFooter><Button variant="outline" disabled={busy} onClick={()=>scenario?open('profiles'):dismiss()}>{scenario?'К сценариям':'Закрыть'}</Button>{!compact&&<Button disabled={busy||blocked||modal==='saveSet'&&(!title.trim()||duplicate)} onClick={apply}><Check size={15}/>{busy?(modal==='reload'?'Загрузка…':'Сохранение…'):modal==='reload'?(error?'Повторить загрузку':'Сбросить и обновить'):modal==='done'?'Подтвердить':modal==='saveSet'?'Сохранить набор':snapshot?'Применить набор':modal==='restart'?'Перезапустить в демо':modal==='unlock'?'Снять ограничения':scenario?'Применить сценарий':'Сохранить изменения'}</Button>}</DialogFooter>
 </DialogContent></Dialog></div>
}
