import {useEffect,useRef,useState,useSyncExternalStore} from 'react'
import {Link} from 'react-router-dom'
import {ArrowRight,RefreshCw,History,Server,Monitor,Package,CheckCircle2,Archive,AlertTriangle,ListChecks,ChevronDown,Clock,GitCommitHorizontal} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {createDemoBackup} from '@/api/client'

declare global {
 interface Window {relayServerSteps?:{key:string,label:string,available:boolean}[]}
}
const current='2.28.0',next='2.28.1'
const actions={install:'Обновление панели',restart:'Перезапуск службы',rebuild:'Переустановка интерфейса',check:'Проверка версии'}
type Task=keyof typeof actions
type Scenario='normal'|'missing'|'error'|'partial'|'disk'|'backup'|'notes'|'rebuildError'|'server'
type Event={title:string,time:string,detail:string,failed:boolean}
type State={version:string,scenario:Scenario,events:Event[],checked:string,task?:Task,steps:string[],stage:number}
const time=()=>new Date().toLocaleTimeString('ru-RU')
let state:State={version:current,scenario:'normal',events:[],checked:time(),steps:[],stage:0}
const listeners=new Set<()=>void>()
function subscribe(fn:()=>void){listeners.add(fn);return ()=>{listeners.delete(fn)}}
function change(values:Partial<State>){
 state={...state,...values}
 listeners.forEach(fn=>fn())
}
const pause=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))
function plan(task:Task,scenario:Scenario){
 const resume=scenario==='partial',local=scenario==='missing'
 const build=local?'Сборка интерфейса на сервере':'Установка готовой сборки'
 const restart=['Перезапуск службы','Проверка доступности панели']
 return task==='check'?['Проверка версии и сборки']:task==='restart'?restart:task==='rebuild'?[build,...restart]:[...(resume?[]:['Резервная копия','Обновление кода и зависимостей']),build,...restart]
}
function blocked(s:Scenario){return s==='disk'||s==='backup'}
async function run(task:Task){
 if(state.scenario==='partial'&&(task==='restart'||task==='rebuild'))return
 if(state.task||task==='install'&&(blocked(state.scenario)||state.scenario==='error'||state.version===next))return
 const steps=plan(task,state.scenario),resume=state.scenario==='partial'
 change({task,steps,stage:0})
 function finish(detail:string,failed=false){
  const event={title:actions[task],time:time(),detail,failed}
  change({task:undefined,events:[event,...state.events].slice(0,8)})
 }
 for(let stage=0;stage<steps.length;stage++){
  change({stage})
  if(stage===0&&task==='install'&&!resume){
   try{await createDemoBackup({before_update:true,pinned:true,comment:'Перед обновлением '+current+' → '+next})}
   catch{finish('Не удалось создать копию. Установка не началась.',true);return}
  }
  await pause(750)
  if(stage===0&&task==='rebuild'&&state.scenario==='rebuildError'){
   change({scenario:'normal'})
   finish('Не удалось загрузить сборку. Прежний интерфейс сохранён, служба не перезапускалась.',true)
   return
  }
 }
 if(task==='check'){
  if(blocked(state.scenario)){
   change({checked:time()})
   finish(state.scenario==='disk'?'На диске недостаточно места.':'Хранилище резервных копий недоступно.',true)
   return
  }
  change({checked:time(),scenario:['error','notes'].includes(state.scenario)?'normal':state.scenario})
  finish(state.version===next?'Установлена последняя версия.':resume?'Нужно завершить установку интерфейса.':'Доступна версия '+next+'.')
 }else if(task==='install'){
  change({version:next,scenario:'normal',checked:time()})
  finish('Версия '+next+' установлена. Панель доступна.')
 }else finish(task==='restart'?'Служба запущена. Панель доступна.':'Интерфейс и Mini App переустановлены. Панель доступна.')
}

export function UpdatesTab(){return <Service ops={false}/>}
export function PanelOpsTab(){return <Service ops/>}
function Service({ops}:{ops:boolean}){
 const {version,scenario,events,checked,task,steps,stage}=useSyncExternalStore(subscribe,()=>state)
 const area=useRef<HTMLDivElement>(null)
 const running=useRef(false)
 useEffect(()=>{
  if(!task&&!running.current)return
  running.current=!!task
  const frame=requestAnimationFrame(()=>area.current?.firstElementChild?.scrollIntoView({block:'nearest'}))
  return ()=>cancelAnimationFrame(frame)
 },[task])
 const [confirm,ask]=useState<Task>()
 const [consent,agree]=useState(false)
 const {isEnabled}=useFeatureModules()
 const readonly=useHaReplicaReadonly()
 const partial=scenario==='partial',error=scenario==='error',missing=scenario==='missing'
 const blockedInstall=blocked(scenario)
 const retry=events[0]?.failed&&events[0].title===actions.rebuild
 const latest=version===next&&!partial&&!error
 const local=missing&&confirm!=='restart'
 const disabled=!!task||readonly
 const title=confirm==='restart'?'Перезапустить панель':confirm==='rebuild'?'Переустановить интерфейс':partial?'Завершить обновление':'Обновить до '+next
 const status=blockedInstall?'Установка заблокирована':task==='install'?'Обновление выполняется':error?'Ошибка проверки':partial?'Установка прервана':latest?'Актуальная версия':missing?'Нет готовой сборки':'Доступно обновление'
 const pending=window.relayServerSteps??[]
 const diagnostics=isEnabled('diagnostics_tests')
 const backup=isEnabled('backups')
 const scenarioControl=<label className="sv-mode">Сценарий демо<select disabled={!!task} value={latest&&scenario==="normal"?"latest":scenario} onChange={e=>{
  const selected=e.target.value
  window.relayServerScenario='normal';window.relayServerResult=[];window.relayVerification=undefined
  window.relayServerSteps=selected==='server'?[
   {key:'nginx',label:'Конфигурация Nginx',available:true},
   {key:'systemd',label:'Службы systemd',available:true}
  ]:undefined
  change({scenario:selected==='latest'?'normal':selected as Scenario,version:['latest','server'].includes(selected)?next:current,checked:time(),events:[]})
 }}><option value="normal">Обновление доступно</option><option value="latest">Актуальная версия</option><option value="missing">Нет сборки · мало памяти</option><option value="error">Ошибка проверки</option><option value="partial">Установка прервана</option>
 <option value="notes">Список изменений недоступен</option>
 <option value="server">Остались настройки сервера</option>
 <option value="disk">Мало места на диске</option>
 <option value="backup">Копия недоступна</option>
 <option value="rebuildError">Сбой переустановки</option></select></label>
 return <div className="st sv" ref={area}>
 {readonly&&<small>Резервный узел · только просмотр</small>}
 {task?<section role="status" className="sv-progress"><div className="st-line"><h2><RefreshCw/>{actions[task]}</h2><small>Шаг {stage+1} из {steps.length}</small></div>
 <progress aria-label="Текущий шаг" value={stage+1} max={steps.length}/><small>{steps[stage]}… Можно перейти на другую вкладку.</small></section>:
 events.length>0&&<div className={events[0].failed?'st-alert':'st-notice'} role="status">{events[0].failed?<AlertTriangle size={18}/>:<CheckCircle2 size={18}/>}<span>{events[0].detail}</span>{retry&&ops?<Button disabled={disabled} variant="outline" onClick={()=>ask('rebuild')}>Повторить переустановку</Button>:diagnostics&&(ops||!latest&&!error)&&<Link to="/settings/tests">Проверить работу →</Link>}</div>}
 {!ops?<><section>
 <div className="st-line"><h2><Package/>Версия панели</h2><Button variant="outline" disabled={!!task} onClick={()=>run('check')}><RefreshCw/>{task==='check'?'Проверяем…':'Проверить снова'}</Button></div>
 <div className="st-stats">
 <div><small>Установлено</small><strong>{version}</strong><small>{latest?'d27c186':'f28ac94'}</small></div>
 <div><small>Доступно</small><strong>{error?'—':next}</strong><small>{error?'Нет данных':'d27c186'}</small></div>
 <div><small>Отставание</small><strong>{error?'—':latest?0:3}</strong><small>изменений кода</small></div>
 <div><small>Сборка интерфейса</small><b>{error?'Не проверена':missing?'Не опубликована':partial?'Не установлена':latest?'Установлена':'Готова'}</b><small>Проверка · {checked}</small></div>
 </div></section>
  {pending.length>0&&<section className="sv-server"><div className="st-line"><h2><AlertTriangle/>Настройки сервера · осталось {pending.length}</h2>{diagnostics&&<Link to="/settings/tests?tab=server">Проверить настройки →</Link>}</div><small>Панель обновлена. Отдельно применяются следующие настройки — {pending.map(s=>s.label).join(', ')}.</small></section>}
 <div className="st-grid sv-columns" key={scenario}><section>
 <div className="st-line"><h2><GitCommitHorizontal/>{error?'Источник обновлений':latest?'Что изменилось':'Что нового'}{!error&&' в '+next}</h2></div>
  {scenario==='notes'?<div className="st-alert"><AlertTriangle size={18}/><span>Версия проверена, но список изменений не загрузился. Нажмите «Проверить снова», чтобы получить описание.</span></div>:error?<div className="st-alert"><AlertTriangle size={18}/><span>Нет связи с GitHub. Проверьте подключение и нажмите «Проверить снова».</span></div>:<>
 {[
 ['Резервные копии','Сравнение перед восстановлением','До замены данных видно, сколько пользователей, клиентов и узлов добавится или исчезнет.'],
 ['Инфраструктура','Диагностика маршрута','История проверок показывает причину сбоя и затронутый узел.'],
 ['Уведомления','Проверка доставки','Предпросмотр объясняет, почему получатель пропущен.']
 ].map(([area,name,text])=><details key={area} className="st-divider"><summary><span><small>{area}</small><b>{name}</b></span><ChevronDown size={16}/></summary><small>{text}</small></details>)}
 {!latest&&!partial&&<details className="st-divider sv-pending"><summary><span><small>В разработке · войдёт в установку</small><b>Дополнительные изменения</b></span><ChevronDown size={16}/></summary><small>После сбоя переустановку интерфейса можно повторить прямо из уведомления. Изменение ещё не вошло в описание релиза.</small></details>}</>}
 </section><section>
 <h2>{latest?<CheckCircle2 className="sv-ok"/>:error||partial||missing||blockedInstall?<AlertTriangle/>:<ListChecks/>}{status}</h2>
 {task==='install'?<small>Дождитесь проверки доступности. Ход операции виден на обеих вкладках.</small>:error?<small>Установленная версия продолжает работать. Установка доступна после успешной проверки.</small>:latest?<small>Панель и интерфейс обновлены. Проверьте работу службы и подключение к узлам.</small>:<>
 <dl className="sv-ready">
 {[
 ['Свободно на диске',scenario==='disk'?'120 МБ · мало места':'8,4 ГБ',scenario==='disk'],
 ['RAM и swap',missing?'1,5 ГБ · мало памяти':'4 ГБ',missing],
 ['Интерфейс',missing?'Сборка на сервере':partial?'Осталось установить':'Сборка готова',missing],
 ['Резервная копия',scenario==='backup'?'Нет доступа':partial?'Создана ранее':'Создадим до запуска',scenario==='backup']
 ].map(([label,value,warn])=><div key={String(label)}><dt>{label}</dt><dd data-warn={warn}>{warn?<AlertTriangle/>:<CheckCircle2/>}{value}</dd></div>)}
 </dl>
 {blockedInstall&&<small role="alert" className="sv-warning">{scenario==='disk'?'Освободите место на диске панели и повторите проверку.':'Проверьте доступ к папке резервных копий. Установка без копии не начнётся.'}</small>}
 {partial&&<details className="sv-return"><summary>Как вернуть прежнюю версию<ChevronDown size={16}/></summary>
 <small>Не перезапускайте службу вручную. Сначала устраните причину сбоя и нажмите «Завершить обновление».</small>
 <small>Если ошибка повторилась, откройте консоль сервера панели. Для возврата к версии {current} используйте команду, которую меню adminpanelaz вывело после неудачного обновления на этом сервере.</small>
 <small>После перезапуска проверьте версию и доступ к панели. Возврат кода не восстанавливает базу данных.</small>
 </details>}
 <details className="sv-plan st-divider"><summary><b>Этапы установки · {plan('install',scenario).length}</b><ChevronDown size={16}/></summary>
 <ol>{plan('install',scenario).map(step=><li key={step}>{step}</li>)}</ol>
 <small><Clock size={14}/> {missing?'До 20 минут':'Несколько минут'} · при перезапуске сеанс прервётся.</small>
 </details>
 {backup&&<Link to="/settings/backup"><Archive/>Резервные копии</Link>}</>}
 {missing&&<small className="sv-warning">Лучше дождаться публикации сборки и проверить снова через 2–5 минут.</small>}
 {!error&&!latest?<Button disabled={disabled||blockedInstall} onClick={()=>{agree(false);ask('install')}}>{task==='install'?'Установка…':blockedInstall?'Установка недоступна':title}{!blockedInstall&&<ArrowRight/>}</Button>:diagnostics&&<Link to="/settings/tests">Перейти к диагностике →</Link>}
 </section></div>
 <small>Обновление затрагивает код, зависимости и интерфейс панели. VPN-узлы и настройки сервера не изменятся. {diagnostics&&<Link to="/settings/tests?tab=server">Настройки сервера →</Link>}</small>
 </>:<>
 <div className="sv-pair">
 <section><h2><Server/>Перезапуск службы</h2>
 <small>Применить изменения из .env или восстановить работу службы adminpanelaz. Код и интерфейс сохранятся.</small>
 <div className="st-foot"><small><Clock/>Несколько секунд</small><Button variant="outline" disabled={disabled||partial} onClick={()=>ask('restart')}>Перезапустить панель</Button></div></section>
 <section><h2><Monitor/>Переустановка интерфейса</h2>
 <small>Если после обновления остался прежний интерфейс, переустановите интерфейс панели и Mini App для версии {version}. Затем служба перезапустится.</small>
 <div className="st-foot"><small><Clock/>{missing?'До 20 минут':'Несколько минут'}</small><Button variant="outline" disabled={disabled||partial} onClick={()=>{agree(false);ask('rebuild')}}>Переустановить интерфейс</Button></div></section>
 </div>
 {partial&&<small>Установка прервана. До её завершения не перезапускайте панель. {isEnabled('system_updates')&&<Link to="/settings/updates">Перейти к обновлению →</Link>}</small>}
 <small>Обе операции прервут сеанс и фоновые задачи панели. VPN-серверы продолжат работу.</small></>}
 {missing&&<section><h2><AlertTriangle/>Недостаточно памяти для надёжной сборки</h2><small>Доступно 1,5 ГБ RAM и swap при рекомендованных 2 ГБ. Сборка на сервере может завершиться ошибкой. Она требует отдельного согласия.</small></section>}
 <section><div className="st-line"><h2><History/>История операций · {events.length}</h2><small>До 8 событий · текущий сценарий</small></div>
 {events.length?events.map((item,i)=><div className="st-divider sv-event" key={i}><small>{item.time}</small><b>{item.title}</b><small>{item.detail}</small></div>):<small>Здесь появятся результаты проверок, обновлений и перезапусков.</small>}</section>
 {scenario==='rebuildError'&&!ops&&isEnabled('panel_ops')&&<small>Чтобы проверить сбой, откройте <Link to="/settings/panel_ops">Перезапуск и пересборка →</Link></small>}
 {scenarioControl}
 <Dialog open={!!confirm} onOpenChange={v=>{if(!v)ask(undefined)}}>
 {confirm&&<DialogContent className="st-dialog sv-dialog"><DialogHeader><DialogTitle>{title}?</DialogTitle>
 <DialogDescription>{confirm==='restart'?'Служба adminpanelaz применит настройки без смены версии.':confirm==='rebuild'?'Заменим интерфейс панели и Mini App для текущей версии '+version+'.':partial?'Продолжим с установки интерфейса.':'Сначала сохраним копию панели. Затем обновим код, зависимости и интерфейс.'}</DialogDescription></DialogHeader>
 {confirm==='install'&&<ol className="sv-steps">{plan(confirm,scenario).map(step=><li key={step}>{step}</li>)}</ol>}
 <p>Панель временно станет недоступна. Сеанс и фоновые задачи прервутся. VPN-серверы не перезапустятся.</p>
 {local&&<label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>Разрешаю сборку на сервере для этого запуска. При нехватке памяти она может прерваться.</label>}
 <DialogFooter><Button variant="outline" onClick={()=>ask(undefined)}>Отменить</Button><Button disabled={disabled||local&&!consent} variant="destructive" onClick={()=>{ask(undefined);run(confirm)}}>{title}</Button></DialogFooter>
 </DialogContent>}
 </Dialog>
 </div>
}
