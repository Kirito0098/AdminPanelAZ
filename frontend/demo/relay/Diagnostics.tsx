import {useEffect,useRef,useState} from 'react'
import {Link,useSearchParams} from 'react-router-dom'
import {Activity,AlertTriangle,CheckCircle2,ChevronDown,Circle,Copy,FileJson,Download,History,Globe,Lock,Play,RefreshCw,Server,SlidersHorizontal,XCircle} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogFooter,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {applyServerConfig,closeIpAccess,getServerConfigPreview,runDemoDiagnostics} from '@/api/client'
import {useProgress} from '@/context/ProgressContext'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useHaReplicaReadonly} from '@/hooks/useHaReplicaReadonly'
import {copyText} from '@/lib/clipboard'
import type {ServerConfigPreview,ServerConfigRow,SiteDiagnosticsReport} from '@/types'

declare global {
 interface Window {relayVerification?:Report;relayServerResult?:ServerConfigRow[];relayCheckMode:string;relayServerScenario:string;relayChecks:[string,string,string][]}
}
const scopes={all:'Все проверки',panel:'Служба и файлы',site:'Домен и доступ',network:'Сеть и прокси'}
const symptoms={
 unavailable:['Не открывается панель','systemd','port','http','nginx','firewall'],
 tls:['Не работает HTTPS','https','http','nginx'],
 gateway:['Ошибка 502','port','http','nginx'],
 service:['Не запускается служба','systemd','files','port'],
 domain:['Нет доступа по домену','https','http','nginx','firewall']
}
const scopeName=(key:string)=>scopes[key]||symptoms[key]?.[0]||'Только проблемные'
const statuses={ok:'В порядке',warn:'Внимание',fail:'Ошибка',idle:'Не проверено'}
const icons={ok:CheckCircle2,warn:AlertTriangle,fail:XCircle,idle:Circle}
const labels={nginx:'Конфигурация Nginx',systemd:'Службы systemd',apt:'Системные пакеты',firewall:'Правила сети',ddns:'Динамический DNS'}
const descriptions={nginx:'Обновить правила проксирования домена панели и перечитать конфигурацию.',systemd:'Обновить файлы служб и перечитать настройки systemd.',apt:'Установить недостающие зависимости.',firewall:'Обновить правила доступа к портам панели.',ddns:'Обновить расписание синхронизации адреса.'}
const sleep=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))
type Check=SiteDiagnosticsReport['results'][number]&{duration_ms:number}
type Report=Omit<SiteDiagnosticsReport,'results'>&{results:Check[],duration_ms:number,started_at:string,scope:string,number:number,changes:string[]}
let last:Report|undefined,scope='all',sequence=0
let retryIds:string[]=[]
const history:Report[]=[]
const known=new Map<string,Check>()
function storeReport(data:Report,label:string,started:string){
 const changes:string[]=[]
 for(const row of data.results){
  const before=known.get(row.id!)
  if(before?.status==='ok'&&row.status!=='ok')changes.push('Новая проблема · '+row.title)
  else if(before&&before.status!=='ok')changes.push((row.status==='ok'?'Исправлено':'Осталась проблема')+' · '+row.title)
  else if(!before&&row.status!=='ok')changes.push('Обнаружено · '+row.title)
  known.set(row.id!,row)
 }
 for(const row of known.values())if(row.status!=='ok'&&!data.results.some(r=>r.id===row.id))changes.push('Не перепроверено · '+row.title)
 const result={...data,scope:label,number:++sequence,started_at:started,changes}
 history.unshift(result)
 if(history.length>12)history.pop()
 return result
}
function download(data:Report){
 const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
 const link=document.createElement('a')
 link.href=url;link.download='relay-diagnostics-'+data.started_at.replace(/[:.]/g,'-')+'.json'
 document.body.append(link);link.click();link.remove()
 window.setTimeout(()=>URL.revokeObjectURL(url),2000)
}
const stamp=(data:Report)=>new Date(data.started_at).toLocaleTimeString('ru-RU')
function Difference({detail}){
 return detail&&<span className="dx-diff"><span><small>Было</small>{detail.removed.join(', ')}</span><span><small>Станет</small>{detail.added.join(', ')}</span></span>
}
function Flag({status}){
 const Icon=icons[status]
 return <span className={'dx-flag dx-'+status}><Icon/>{statuses[status]}</span>
}
export default function Diagnostics(){
 const [params,setParams]=useSearchParams()
 const {isEnabled}=useFeatureModules()
 const serverEnabled=isEnabled('system_updates')
 const server=serverEnabled&&params.get('tab')==='server'
 const readonly=useHaReplicaReadonly()
 const {trackBackgroundTask}=useProgress()
 const [report,setReport]=useState(last),[group,setGroup]=useState(scope)
 const [filter,show]=useState('all'),[expanded,expand]=useState(''),[json,toggleJson]=useState(false)
 const [busy,wait]=useState(''),[notice,tell]=useState(''),[error,fail]=useState(''),[confirm,ask]=useState(false)
 const [preview,setPreview]=useState<ServerConfigPreview>(),[selected,pick]=useState<string[]>([]),[rows,display]=useState(window.relayServerResult??[])
 const [verification,setVerification]=useState(window.relayVerification)
 function rememberVerification(data?:Report){
  window.relayVerification=data
  setVerification(data)
 }
 const [mode,scenario]=useState(window.relayCheckMode),[serverMode,choose]=useState(window.relayServerScenario)
 const output=useRef<HTMLPreElement>(null)
 useEffect(()=>{if(json&&!server){output.current?.focus();output.current?.scrollIntoView({block:'center'})}},[json,server])
 const area=useRef<HTMLDivElement>(null)
 const problems=[...known.values()].filter(r=>r.status!=='ok').map(r=>r.id!)
 const checks=window.relayChecks.filter(([id])=>group==='retry'?retryIds.includes(id):group==='all'||symptoms[group]?.slice(1).includes(id)||group===({systemd:'panel',files:'panel',port:'panel',https:'site',http:'site',nginx:'network',firewall:'network'})[id])
 const locked=!!busy||readonly
 const impact=preview?.nginx_impact
 const steps=preview?.steps??[]
 const chosen=steps.filter(s=>selected.includes(s.key))
 const nginx=selected.includes('nginx')
 const risk=!!impact?.warnings.length
 function clear(){tell('');fail('')}
 function status(id:string){return report?.results.find(r=>r.id===id)?.status||'idle'}
 function save(data?:Report){
  last=data
  setReport(data);show('all');toggleJson(false)
  expand(data?.results.find(r=>r.status==='fail')?.id||data?.results.find(r=>r.status==='warn')?.id||'')
 }
 async function run(only=false,all=false){
  if(busy)return
  if(only)retryIds=problems
  const key=all?'all':only?'retry':group
  const ids=all?window.relayChecks.map(([id])=>id):only?retryIds:checks.map(([id])=>id)
  const started=new Date().toISOString()
  scope=key;setGroup(key)
  clear();wait('check');save()
  try{
   await sleep(900)
   const result=storeReport(await runDemoDiagnostics(ids),scopeName(key),started)
   if(result.summary.fail&&!window.relayServerSteps?.some(s=>s.key==='nginx')){
    window.relayServerSteps=[...(window.relayServerSteps||[]),{key:'nginx',label:labels.nginx,available:true}]
   }
   save(result)
  }catch{fail('Сервер не ответил вовремя. Проверьте соединение и повторите диагностику.');if(mode==='timeout'){window.relayCheckMode='normal';scenario('normal')}}
  finally{wait('')}
 }
 async function refresh(){
  wait('load')
  try{
   const data=await getServerConfigPreview()
   setPreview(data)
   pick(data.steps.filter(s=>s.available&&!(s.key==='nginx'&&data.nginx_impact.warnings.length)).map(s=>s.key))
  }catch{setPreview(undefined);pick([]);fail('Не удалось получить план. Проверьте подключение и повторите проверку.')}
  finally{wait('')}
 }
 useEffect(()=>{clear();ask(false);if(server)void refresh()},[server])
 useEffect(()=>{
  if(error||notice||busy==='check')area.current?.scrollIntoView({block:'start'})
 },[error,notice,busy])
 async function copy(value:string){
  clear()
  try{if(await copyText(value)){tell('Скопировано в буфер обмена.');return}}catch{}
  fail('Копирование недоступно. Выделите текст вручную.')
 }
 async function apply(){
  if(locked)return
  clear();ask(false);wait('apply')
  try{
   if(!server){
    await closeIpAccess()
    scenario(window.relayCheckMode)
    save(storeReport(await runDemoDiagnostics(checks.map(([id])=>id)),'После закрытия доступа по IP',new Date().toISOString()))
    tell('Доступ по IP закрыт. Проверка повторена.')
    wait('');return
   }
   const job=await applyServerConfig(selected)
   trackBackgroundTask(job.task_id,{
    onComplete:async t=>{
     const result=t.result as {rows:ServerConfigRow[],success:boolean}
     rememberVerification()
     const outcome=result.rows;window.relayServerResult=outcome;display(outcome);choose(window.relayServerScenario)
     if(outcome.some(r=>r.step==='nginx'&&r.status==='ok')&&mode==='failure'){
      window.relayCheckMode='normal';scenario('normal');save()
     }
     if(result.success)tell('Применено шагов · '+outcome.length+'. Другие настройки не изменились.')
     else fail('Часть настроек не применена. Проверьте результат каждого шага и повторите оставшиеся.')
     if(outcome.some(r=>r.status==='ok')){
      const started=new Date().toISOString()
      wait('verify')
      try{
       await sleep(250)
       const verified=storeReport(await runDemoDiagnostics(window.relayChecks.map(([id])=>id)),'После применения настроек',started)
       scope='all';setGroup(scope);save(verified);rememberVerification(verified)
      }catch{save();fail('Автоматическая диагностика не ответила. Проверьте результаты применения ниже и повторите диагностику.')}
     }
     void refresh()
    },onError:()=>{fail('Не удалось подтвердить результат. Проверьте состояние сервера.');wait('')}
   })
  }catch{wait('');fail('Не удалось применить изменения. Повторите проверку.')}
 }
 function sample(value:string){
  clear();choose(value);window.relayServerScenario=value
  const keys=value==='normal'?[]:value==='full'?Object.keys(labels):['nginx','systemd']
  window.relayServerSteps=keys.map(key=>({key,label:labels[key],available:true}))
  rememberVerification();window.relayServerResult=[];display([]);void refresh()
 }
 const order={fail:0,warn:1,ok:2,idle:3}
 const visible=checks.slice().sort(([a],[b])=>order[status(a)]-order[status(b)]).filter(([id])=>filter==='all'||status(id)===filter)
 const summary=report?.summary
 return <div className="st sv dx" ref={area}>
 {serverEnabled&&<nav className="sh-sub" aria-label="Диагностика">{['Проверка работы','Настройки сервера'].map((name,i)=><button key={i} aria-pressed={server===!!i} disabled={!!busy} onClick={()=>{
  const next=new URLSearchParams(params);if(i)next.set('tab','server');else next.delete('tab');setParams(next)
 }}>{name}</button>)}</nav>}
 {readonly&&<small>Резервный узел · доступен только просмотр и проверка.</small>}
 {error&&<div role="alert" className="st-alert"><AlertTriangle size={16}/><span>{error}</span></div>}
 {notice&&<div role="status" className="st-notice"><CheckCircle2 size={16}/><span>{notice}</span></div>}
 {!server?<><section>
 <div className="st-line"><h2><Activity/>{busy==='check'?'Проверяем панель':!summary?'Сервер панели':summary.fail?'Обнаружены ошибки':summary.warn?'Есть предупреждения':'Выбранные проверки пройдены'}</h2>
 <div className="dx-tools"><select aria-label="Область проверки" disabled={!!busy} value={group} onChange={e=>{scope=e.target.value;setGroup(scope);save();clear()}}><optgroup label="По компонентам">{Object.entries(scopes).map(([v,name])=><option key={v} value={v}>{name}</option>)}</optgroup><optgroup label="По симптомам">{Object.keys(symptoms).map(key=><option key={key} value={key}>{scopeName(key)}</option>)}</optgroup>{group==='retry'&&<option value="retry">Только проблемные</option>}</select>
 <Button disabled={!!busy} onClick={()=>run()}>{report||error?<RefreshCw/>:<Play/>}{busy==='check'?'Проверяем…':report||error?'Проверить снова':'Запустить диагностику'}</Button></div></div>
 <small>adminpanelaz · panel.example.test · {report?'Проверено в '+stamp(report)+' · '+report.duration_ms+' мс':'Проверка не меняет настройки'}</small>
 {!summary&&!busy&&<div className="dx-symptoms"><small>Быстрый выбор по симптому</small>{Object.keys(symptoms).map(key=><button key={key} aria-pressed={group===key} onClick={()=>{scope=key;setGroup(key);clear()}}>{scopeName(key)}</button>)}</div>}
 {busy==='check'&&<progress aria-label="Проверка сервера"/>}
 {summary&&<div className="st-line"><div className="st-picks">{[['all','Все',checks.length],['fail','Ошибки',summary.fail],['warn','Внимание',summary.warn],['ok','Успешно',summary.ok]].map(([key,name,n])=><button key={key} aria-pressed={filter===key} disabled={!n} onClick={()=>show(String(key))}>{name} · {n}</button>)}</div>
 {problems.length>0&&<Button variant="outline" className="dx-retry" onClick={()=>run(true)}><RefreshCw/>Только проблемные · {problems.length}</Button>}</div>}
 {!!report?.changes.length&&<div className="dx-changes">{report.changes.map(line=><small key={line}>{line}</small>)}</div>}
 </section>
 <div className="st-grid"><section><div className="st-line"><h2><SlidersHorizontal/>Шаги проверки · {visible.length}</h2></div>
 {visible.map(([id,title,detail])=>{
 const row=report?.results.find(r=>r.id===id)
 return <div key={id} className="st-divider"><button className="dx-row" aria-expanded={expanded===id} onClick={()=>expand(expanded===id?'':id)}><b>{title}</b>{row&&<small className="dx-time">{row.duration_ms} мс</small>}<Flag status={status(id)}/><ChevronDown/></button>
 {expanded===id&&<div className="dx-detail"><small>{row?.detail||'Ожидаемый результат'}{!row&&' · '+detail}</small>
 {row?.hint_ru&&<p>{row.hint_ru}</p>}
 {row?.action&&<Button disabled={locked} variant="outline" onClick={()=>ask(true)}><Lock/>Закрыть доступ по IP</Button>}
 {row?.status==='fail'&&serverEnabled&&<Link to="/settings/tests?tab=server">Настройки сервера →</Link>}</div>}</div>
 })}</section>
 <aside><section><h2><FileJson/>Отчёт</h2>
 {report?<><small>JSON · {report.scope} · {stamp(report)}</small><Button variant="outline" onClick={()=>toggleJson(!json)}>{json?'Скрыть JSON':'Посмотреть JSON'}</Button>
 <Button variant="outline" onClick={()=>copy(JSON.stringify(report,null,2))}><Copy/>Скопировать JSON</Button><Button variant="outline" className="dx-save" onClick={()=>download(report)}><Download/>Скачать JSON</Button></>:<small>После проверки здесь появится отчёт с результатами и рекомендациями.</small>}</section>
 {!!report?.recommended_commands.length&&<section><h2><Server/>Команды проверки</h2><small>Для консоли сервера панели</small>{report.recommended_commands.map(cmd=><button className="dx-command" key={cmd} onClick={()=>copy(cmd)} aria-label={'Скопировать '+cmd}><code>{cmd}</code><Copy/></button>)}</section>}
 </aside></div>
 {json&&report&&<section><div className="st-line"><h2><FileJson/>JSON-отчёт</h2><Button variant="outline" onClick={()=>toggleJson(false)}>Закрыть отчёт</Button></div><pre ref={output} tabIndex={0}>{JSON.stringify(report,null,2)}</pre></section>}
 {history.length>0&&<section className="dx-history"><div className="st-line"><h2><History/>История диагностики · {history.length}</h2><small>До 12 отчётов за сеанс</small></div>
 {history.map(item=><details className="st-divider" key={item.number}><summary><span><b>№ {item.number} · {item.scope}</b><small>{stamp(item)} · {item.duration_ms} мс · Ошибок {item.summary.fail} · Предупреждений {item.summary.warn}</small></span><ChevronDown/></summary>
 <div className="dx-detail">{item.changes.map(line=><small key={line}>{line}</small>)}
 {item.results.map(r=><div key={r.id} className="dx-past"><span>{r.title} · {r.duration_ms} мс</span><Flag status={r.status}/></div>)}
 <Button variant="outline" onClick={()=>download(item)}><Download/>Скачать JSON</Button></div></details>)}</section>}
 <label className="sv-mode">Сценарий демо<select disabled={!!busy} value={mode} onChange={e=>{scenario(e.target.value);window.relayCheckMode=e.target.value;save();clear()}}>
 <option value="normal">Штатная работа</option><option value="warning">Доступ по IP</option><option value="failure">Ошибка прокси</option><option value="timeout">Тайм-аут</option></select></label></>:<>
 <section><div className="st-line"><h2><Server/>Настройки сервера</h2><Button disabled={!!busy} variant="outline" onClick={()=>{clear();void refresh()}}><RefreshCw/>Проверить снова</Button></div>
 <small>{busy==='verify'?'Проверяем панель после изменений…':busy==='apply'?'Применяем настройки…':busy==='load'?'Получаем план…':!preview?'План недоступен':steps.length?'Ожидают применения · '+steps.length:'Все настройки актуальны'} · panel.example.test</small></section>
 {rows.length>0&&<section><div className="st-line"><h2><Activity/>Результаты применения</h2><Button disabled={!!busy} variant="outline" onClick={()=>{const next=new URLSearchParams(params);next.delete('tab');setParams(next);void run(false,true)}}>Повторить диагностику</Button></div>
 {verification&&<div className="dx-detail dx-verified"><b>Автоматическая проверка · {stamp(verification)}</b><small>Успешно {verification.summary.ok} · Ошибок {verification.summary.fail} · Предупреждений {verification.summary.warn}</small>{verification.changes.map(line=><small key={line}>{line}</small>)}</div>}
 {rows.map(r=><div key={r.step} className="st-divider"><div className="st-line"><b>{r.label}</b><Flag status={r.status==='ok'?'ok':'fail'}/></div><small>{r.detail}</small></div>)}</section>}
 <div className="st-grid"><section><h2><SlidersHorizontal/>План изменений</h2>
 {steps.map(s=><label key={s.key} className="dx-step st-divider"><input type="checkbox" checked={selected.includes(s.key)} disabled={locked||!s.available} onChange={e=>pick(e.target.checked?[...selected,s.key]:selected.filter(k=>k!==s.key))}/><span><b>{s.label}</b><small>{descriptions[s.key]}</small><Difference detail={preview?.details[s.label]}/></span></label>)}
 {!steps.length&&preview&&<small>Серверу не требуются изменения. Повторите проверку после обновления панели.</small>}
 {steps.length>0&&<div className="st-foot"><small>Выбрано {chosen.length} из {steps.length}</small><Button disabled={locked||!chosen.length} onClick={()=>ask(true)}>Применить выбранное</Button></div>}
 </section><aside><section><h2><Globe/>Влияние на Nginx</h2>
 {risk&&<small className="sv-warning">{impact.warnings[0]} {!nginx&&'Шаг исключён из выбора.'}</small>}
 {impact?.vhosts.map(v=><div key={v.host} className="st-divider"><b>{v.host}</b><small>{v.will_change&&nginx?'Изменится конфигурация':'Без изменений'}</small></div>)}
 <small>VPN-узлы не затрагиваются.</small></section></aside></div>
 <label className="sv-mode">Сценарий демо<select value={serverMode} disabled={!!busy} onChange={e=>sample(e.target.value)}>
 <option value="normal">Штатная работа</option><option value="full">Все пять шагов</option><option value="risk">Сторонний сайт</option><option value="failure">Частичный сбой</option></select></label>
 </>}
 <Dialog open={confirm} onOpenChange={ask}>{confirm&&<DialogContent className="st-dialog sv-dialog"><DialogHeader><DialogTitle>{server?'Применить настройки сервера?':'Закрыть доступ по IP?'}</DialogTitle><DialogDescription>{server?'Сервер панели · panel.example.test':'Панель останется доступна только по домену panel.example.test.'}</DialogDescription></DialogHeader>
 {server?<><ul className="dx-list">{chosen.map(s=><li key={s.key}><b>{s.label}</b><Difference detail={preview?.details[s.label]}/></li>)}</ul>{nginx&&risk&&<p className="sv-warning">{impact.warnings[0]}</p>}<p>После применения автоматически проверим панель. Остальные шаги не выполнятся. Панель и VPN-узлы не перезапустятся.</p></>:<p>Nginx отклонит подключения по IP и чужим именам. Если перед панелью есть другой прокси, проверьте передачу домена в Host и SNI, иначе прокси потеряет связь.</p>}
 <DialogFooter><Button variant="outline" onClick={()=>ask(false)}>Отменить</Button><Button disabled={locked} variant="destructive" onClick={apply}>{server?'Применить':'Закрыть доступ'}</Button></DialogFooter></DialogContent>}</Dialog>
 </div>
}
