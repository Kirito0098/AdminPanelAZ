import {useEffect,useState} from 'react'
import {useSearchParams} from 'react-router-dom'
import {Globe,Lock,ShieldCheck,ArrowRight,RefreshCw,Cloud,Server,CheckCircle2,AlertTriangle,Copy,History,Monitor,Workflow,ChevronDown} from 'lucide-react'
import {useFeatureModules} from '@/context/FeatureModulesContext'
import {useUnsavedGuard} from '@/hooks/useUnsavedGuard'
import {isValidAccessPath,normalizeAccessPathInput} from '@/lib/panelBase'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Button} from '@/components/ui/button'
import {Switch} from '@/components/ui/switch'

const tabs={publish:'Публикация',ddns:'Динамический DNS',cloudflare:'Cloudflare'}
const certs={le:"Let’s Encrypt",custom:'Свой сертификат',selfsigned:'Самоподписанный'}
const modes={nginx:'Nginx',uvicorn:'Uvicorn · HTTPS',http:'Прямой HTTP'}
const examples={normal:'Штатная работа',status:'Сайт StatusOpenVPN',absent:'Нет Nginx',dns:'Ошибка DNS',port:'Порт занят',expired:'Сертификат истёк',fail:'Ошибка применения'}
const initial='panel.example.test'
const state={
 publish:{mode:'nginx',ssl:'le',domain:initial,withPath:true,path:'/admin',backend:'8000',https:'443',http:'80',email:'',portal:true,portalHost:'portal.example.test',integrate:false,autoInclude:true,cert:'/etc/ssl/panel.crt',key:'/etc/ssl/panel.key'},
 ddns:{provider:'none',sub:'',host:'',user:'',secret:'',configured:false,timer:true},
 cloudflare:{proxy:false,lock:false,auto:false,days:'7'}
}
const hostOk=s=>s.length<=253&&s.includes('.')&&s.split('.').every(x=>/^(?!-)[a-z0-9-]{1,63}(?<!-)$/i.test(x))
const serverIp='203.0.113.12'
const knownCert={cert:'/etc/letsencrypt/live/'+initial+'/fullchain.pem',key:'/etc/letsencrypt/live/'+initial+'/privkey.pem'}
const portalUrl=p=>{
 const plain=p.mode==='http',port=p.mode==='nginx'?p.https:p.backend
 return (plain?'http':'https')+'://'+p.portalHost+(+port===(plain?80:443)?'':':'+port)+'/p/'
}
const address=p=>{
 const plain=p.mode==='http',port=p.mode==='nginx'?p.https:p.backend
 return (plain?'http':'https')+'://'+(plain?serverIp:p.domain||serverIp)+(+port===(plain?80:443)?'':':'+port)+(p.mode==='nginx'?normalizeAccessPathInput(p.path):'')+'/'
}
const provider={none:'Отключён',duck:'DuckDNS',noip:'No-IP'}
const ddnsHost=d=>d.provider==='duck'?d.sub+'.duckdns.org':d.provider==='noip'?d.host:''
function errors(p,scenario){
 const nginx=p.mode==='nginx',tls=p.mode!=='http',le=tls&&p.ssl==='le'
 const ports=nginx?[p.backend,p.https,p.http]:[p.backend]
 const issues=[]
 if(tls&&((le||nginx||p.domain)&&!hostOk(p.domain))||(le&&/^([0-9.]+)$/.test(p.domain)))issues.push('Укажите домен панели без протокола, пути и порта.')
 if(tls&&['vpn.example.test','wg.example.test'].includes(p.domain))issues.push('Этот домен занят VPN. Выберите отдельный адрес панели.')
 if(ports.some(v=>!/^\d+$/.test(v)||+v<1||+v>65535))issues.push('Допустимые порты от 1 до 65535.')
 else if(new Set(ports.map(Number)).size!==ports.length)issues.push('Порты приложения, HTTPS и HTTP должны различаться.')
 if(nginx&&!isValidAccessPath(p.path))issues.push('Проверьте путь. Например, /admin. Служебные пути зарезервированы.')
 if(nginx&&p.withPath&&isValidAccessPath(p.path)&&!normalizeAccessPathInput(p.path))issues.push(p.integrate?'Для существующего сайта нужен отдельный путь.':'Введите путь или выберите «Только домен».')
 if(tls&&p.ssl==='custom'&&p.cert===knownCert.cert&&(p.domain!==initial||scenario==='expired'))issues.push('Выберите действующий сертификат для этого домена.')
 if(nginx&&scenario==='status'&&p.domain===initial&&!p.integrate)issues.push('На домене работает StatusOpenVPN. Включите существующий сайт или выберите другой домен.')
 if(nginx&&p.integrate&&scenario==='absent')issues.push('На сервере нет Nginx. Отключите использование существующего сайта.')
 if(nginx&&p.integrate&&scenario==='status'&&p.domain===initial&&/^\/status(\/|$)/i.test(normalizeAccessPathInput(p.path)))issues.push('Путь /status/ занят StatusOpenVPN. Выберите другой путь.')
 if(p.portal&&(!hostOk(p.portalHost)||[tls?p.domain:'','vpn.example.test','wg.example.test'].includes(p.portalHost)))issues.push('Укажите отдельный домен портала.')
 if(le&&p.email&&!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(p.email))issues.push('Проверьте адрес электронной почты.')
 if(tls&&p.ssl==='custom'&&(![p.cert,p.key].every(v=>/^\/[a-zA-Z0-9_./-]+$/.test(v)&&!v.split('/').includes('..'))||p.cert===p.key))issues.push('Нужны разные абсолютные пути к файлам сертификата и ключа.')
 if(tls&&p.domain&&scenario==='dns')issues.push('Домен указывает на другой сервер. Проверьте записи A и AAAA.')
 if(scenario==='port')issues.push('Порт '+(nginx?p.https:p.backend)+' занят другим процессом. Проверьте службу на сервере.')
 return issues
}
const journal=[]
let renewed=false
const dateIn=days=>new Date(Date.now()+days*86400000).toLocaleDateString('ru-RU')
const presets=[
 ['Свой домен','Без пути · Nginx и Let’s Encrypt'],
 ['Существующий сайт','Отдельный путь на сайте'],
 ['Динамический IP','DuckDNS или No-IP'],
 ['Через Cloudflare','Настроить проксирование'],
 ['Ручная настройка','Выбрать способ и порты']
]
export default function Publication(){
 const {isEnabled}=useFeatureModules()
 const portalEnabled=isEnabled('client_portal')
 const [params,setParams]=useSearchParams()
 const tab=Object.hasOwn(tabs,params.get('tab'))?params.get('tab'):'publish'
 const [draft,set]=useState({...state}),[scenario,mode]=useState('normal'),[popup,show]=useState(''),[notice,tell]=useState('')
 const [stamp,stampAt]=useState({})
 const p=draft.publish,d=draft.ddns,c=draft.cloudflare,current=state.publish,v=draft[tab]
 const nginx=p.mode==='nginx',tls=p.mode!=='http',enabled=current.mode==='nginx'
 const changed=k=>JSON.stringify(draft[k])!==JSON.stringify(state[k])
 useUnsavedGuard(Object.keys(tabs).some(changed))
 function patch(values){set({...draft,[tab]:{...v,...values}});tell('')}
 function go(key){setParams(key==='publish'?{}:{tab:key});tell('')}
 function field(key,label,props={}){
  return <label className="pd-field">{label}<input autoComplete="off" {...props} value={v[key]} onChange={e=>patch({[key]:['domain','portalHost','host','sub'].includes(key)?e.target.value.trim().toLowerCase():e.target.value})}/></label>
 }
 function choices(key,opts){
  return <div className="pd-seg" data-choice={key}>{Object.entries(opts).map(([id,title])=><button key={id} aria-pressed={v[key]===id} onClick={()=>patch(key==='provider'?{provider:id,secret:'',configured:state.ddns.provider===id&&state.ddns.configured}:{[key]:id})}>{title}</button>)}</div>
 }
 function toggle(key,label,hint,disabled=false){
  return <div className="pd-toggle"><div><b>{label}</b><small>{hint}</small></div><Switch aria-label={label} disabled={disabled} checked={v[key]} onCheckedChange={x=>patch(key==='integrate'&&x?{integrate:true,withPath:true,path:p.path||lastPath}:key==='proxy'&&!x?{proxy:false,lock:false,auto:false}:{[key]:x})}/></div>
 }
 const [until,deadline]=useState(0),[seconds,tick]=useState(120)
 const [lastPath,rememberPath]=useState('/admin')
 const [advanced,expand]=useState(false)
 const pending=popup==='pending'||popup==='login'
 function record(result,changes=diff,title=tabs[tab]){
  journal.unshift({time:new Date().toLocaleString('ru-RU'),title,result,changes})
 }
 function rollback(reason){
  record(reason)
  deadline(0);show('');set({...draft,[tab]:state[tab]});tell(reason+' · восстановлены прежние настройки')
 }
 useEffect(()=>{
  if(!until)return
  const timer=setInterval(()=>{
   const left=Math.ceil((until-Date.now())/1000)
   if(left<=0)rollback('Автооткат через 120 секунд')
   else tick(left)
  },500)
  return ()=>clearInterval(timer)
 },[until])
 function preset(i){
  show('')
  if(i===2){if(d.provider==='none')set({...draft,ddns:{...d,provider:'duck'}});go('ddns');return}
  if(i===3&&enabled){set({...draft,cloudflare:{...c,proxy:true}});go('cloudflare');return}
  if(i===4){expand(true);tell('Настройте способ публикации и порты вручную.');return}
  patch({mode:'nginx',ssl:'le',integrate:i===1,withPath:i===1,path:i===1?p.path||lastPath:''})
  tell(i===3?'Сначала примените Nginx, затем откройте Cloudflare.':'Проверьте домен и путь перед применением.')
 }
 const statusSite=nginx&&scenario==='status'&&p.domain===initial
 const reuse=tls&&p.ssl==='le'&&p.domain===initial&&scenario!=='expired'&&!(p.mode==='uvicorn'&&p.portal)
 const portalBase=tls&&hostOk(p.domain)&&!/^([0-9.]+)$/.test(p.domain)?p.domain:'example.test'
 const suggestion=portalBase.startsWith('portal.')?'clients.'+portalBase.slice(7):'portal.'+(portalBase.split('.').length>=3?portalBase.replace(/^(panel|admin|app|ui|cp|manage)\./,''):portalBase)
 const installing=nginx&&scenario==='absent'
 const problems=errors(portalEnabled?p:{...p,portal:false},scenario)
 const steps=['Проверяем параметры',...(nginx?[scenario==='absent'?'Устанавливаем Nginx':p.integrate?'Сохраняем копию конфигурации':'Проверяем Nginx']:[]),...(tls?[reuse?'Подключаем найденный сертификат':'Настраиваем HTTPS']:[]),...(p.portal&&portalEnabled?['Настраиваем клиентский портал']:[]),'Проверяем новый адрес']
 const [stage,setStage]=useState(0)
 useEffect(()=>{
  if(popup!=='running')return
  const timer=setTimeout(()=>{
   if(stage+1<steps.length){setStage(stage+1);return}
   tick(120);deadline(Date.now()+120000);show('pending')
  },550)
  return ()=>clearTimeout(timer)
 },[popup,stage,steps.length])
 const ddnsIssue=d.provider!=='none'&&(!hostOk(ddnsHost(d))||d.provider==='duck'&&!/^[a-z0-9-]+$/.test(d.sub)||d.provider==='noip'&&!d.user.trim()||!d.configured&&!d.secret.trim())
 const issue=tab==='publish'?problems[0]:tab==='ddns'?ddnsIssue?'Заполните данные провайдера и укажите тестовый секрет.':'':!enabled?'Cloudflare доступен при публикации через Nginx.':c.auto&&(!Number.isInteger(+c.days)||+c.days<1||+c.days>90)?'Интервал от 1 до 90 дней.':''
 const expired=scenario==='expired'&&current.mode!=='http'
 const bad=enabled&&scenario==='absent'||scenario==='port'||scenario==='dns'&&current.mode!=='http'||expired
 const renewal=tab==='publish'&&expired&&tls&&p.ssl==='le'&&!changed(tab)
 function renew(){
  const failed=['fail','dns','port'].includes(scenario)
  record(failed?'Ошибка продления':'Продлён', [['Домен',current.domain],['Результат',failed?examples[scenario]:'До '+dateIn(90)]],'Сертификат')
  if(!failed){renewed=true;mode('normal')}
  tell(failed?'Продление не выполнено · '+examples[scenario]:'Сертификат продлён до '+dateIn(90));show('')
 }
 const risky=tab==='publish'||tab==='cloudflare'&&(state.cloudflare.lock!==c.lock||state.cloudflare.proxy!==c.proxy)
 function apply(){
  if(issue)return
  if(scenario==='fail'){record('Ошибка применения');show('failure');return}
  if(tab==='publish'&&!pending){setStage(0);show('running');return}
  if(risky&&!pending){tick(120);deadline(Date.now()+120000);show('pending');return}
  if(until&&Date.now()>=until){rollback('Автооткат через 120 секунд');return}
  if(pending&&popup!=='login'){show('login');return}
  deadline(0)
  record('Применено')
  if(tab==='publish'&&(p.domain!==current.domain||p.ssl!==current.ssl||!tls))renewed=false
  let saved={...v}
  if(tab==='ddns')saved={...d,configured:d.provider!=='none',secret:''}
  if(tab==='publish'&&!nginx){
   saved={...p,path:'',withPath:false,integrate:false}
   state.cloudflare={...state.cloudflare,proxy:false,lock:false,auto:false}
  }
  if(tab==='publish'&&!portalEnabled)saved.portal=false
  if(tab==='publish')window.relayPublication={mode:saved.mode,domain:saved.domain,portal:saved.portal,portalHost:saved.portalHost,port:saved.mode==='nginx'?saved.https:saved.backend}
  if(tab==='publish'&&(scenario==='absent'&&nginx||!tls||p.ssl!==current.ssl||p.domain!==current.domain))mode('normal')
  state[tab]=saved
  window.relayProxyEnabled=state.cloudflare.proxy
  set({...draft,[tab]:saved,...(tab==='publish'&&!nginx?{cloudflare:state.cloudflare}:{})})
  show('');tell('Сохранено в демо · '+(tab==='publish'?address(saved):tabs[tab]))
 }
 function update(){
  record(scenario==='fail'?'Ошибка обновления':'Обновлено',[],tabs[tab]+' · вручную')
  if(scenario==='fail'){tell('Ошибка обновления. Сохранённые настройки не изменились.');return}
  const time=new Date().toLocaleTimeString('ru-RU')
  stampAt({...stamp,[tab]:time});tell('Обновлено в демо · '+time)
 }
 const now=address(current)
 const portal=x=>portalEnabled&&x.portal?portalUrl(x):'Отключён'
 const method=x=>modes[x.mode]+(x.mode==='http'?'':' · '+certs[x.ssl])
 const rows=tab==='publish'?[['Адрес панели',now,address(p)],['Публикация',method(current),method(p)],['Портал',portal(current),portal(p)],['Порт приложения',current.backend,p.backend],...(nginx?[['Порт HTTP',current.http,p.http],['Сайт',current.integrate?'Общий':'Отдельный',p.integrate?'Общий':'Отдельный']]:[])]:tab==='ddns'?[['Провайдер',provider[state.ddns.provider],provider[d.provider]],['Имя',ddnsHost(state.ddns)||'—',ddnsHost(d)||'—'],['Обновление',state.ddns.provider==='none'?'—':state.ddns.timer?'Автоматически':'Вручную',d.provider==='none'?'—':d.timer?'Автоматически':'Вручную']]:[['Проксирование',state.cloudflare.proxy?'Включено':'Выключено',c.proxy?'Включено':'Выключено'],['Прямой доступ',state.cloudflare.lock?'Ограничен':'Разрешён',c.lock?'Ограничен':'Разрешён'],['Обновление IP',state.cloudflare.auto?state.cloudflare.days+' дн.':'Вручную',c.auto?c.days+' дн.':'Вручную']]
 if(tab==='publish'){
  if(installing)rows.push(['Nginx','Отсутствует','Установить'])
  if(nginx&&p.integrate)rows.push(['Подключение сайта',current.integrate?(current.autoInclude?'Автоматически':'Вручную'):'—',p.autoInclude?'Автоматически':'Вручную'])
  if(!nginx&&state.cloudflare.proxy)rows.push(['Cloudflare','Включён','Отключён'])
  if(tls&&p.ssl==='le')rows.push(['Почта',current.email||'—',p.email||'—'])
  if(tls&&p.ssl==='custom')rows.push(['Сертификат',current.cert,p.cert],['Ключ',current.key,p.key])
 }
 if(tab==='ddns'&&d.provider!=='none'){
  if(d.provider==='noip')rows.push(['Логин',state.ddns.user||'—',d.user||'—'])
  if(d.secret)rows.push(['Секрет','', 'Будет заменён'])
 }
 const diff=rows.filter(([,a,b])=>a!==b)
 const days=expired?0:renewed?90:68
 const planned=tls&&(p.domain!==current.domain||p.ssl!==current.ssl||current.mode==='http')
 const checks=[
  ...(tls&&p.domain?[['DNS',scenario==='dns'?'Другой сервер':p.domain?'203.0.113.12':'По IP',scenario==='dns','Сверьте записи A и AAAA с адресом сервера. Для проксируемого домена проверьте адрес источника в Cloudflare.']]:[]),
  ...(nginx||tls&&p.ssl==='le'?[['HTTP · '+(nginx?p.http:80),'Доступен',false,'Для проверки HTTP-01 нужен входящий порт 80. Проверьте правила сети и перенаправление.']]:[]),
  [(tls?'HTTPS':'HTTP')+' · '+(nginx?p.https:p.backend),scenario==='port'?'Занят':'Доступен',scenario==='port','Проверьте, какая служба слушает порт. При конфликте выберите свободный порт или используйте существующий сайт.'],
  ['TLS',!tls?'Отключён':planned?'После настройки':expired?'Истёк':p.ssl==='selfsigned'?'Самоподписанный':days+' дн.',!tls||!planned&&expired||p.ssl==='selfsigned',p.ssl==='le'&&tls?'Проверьте домен и порт 80 перед продлением.':'Для доверенного HTTPS укажите действующий сертификат и ключ.'],
  ...(nginx?[['Nginx',scenario==='absent'?'Будет установлен':statusSite?'StatusOpenVPN':'Установлен',scenario==='absent'||statusSite&&!p.integrate,scenario==='absent'?'При публикации Nginx установится автоматически. Проверьте порты 80 и 443.':statusSite?'Сохраните /status/ для StatusOpenVPN. Выберите отдельный путь для панели.':'Проверьте конфигурацию сайта перед публикацией.']]:[]),
  ...(portalEnabled&&p.portal?[['Портал',!nginx?'Не подтверждён':!hostOk(p.portalHost)||p.domain===p.portalHost?'Проверьте домен':'Отдельный сайт',!nginx||!hostOk(p.portalHost)||p.domain===p.portalHost,portalUrl(p)+' · '+(nginx?'Создайте запись DNS для портала.':'Проверка готовности поддерживает только Nginx.')]]:[]),
  ['Панель',problems.length||expired&&!planned&&tls?'Нужна проверка':installing||changed('publish')?'После применения':'Доступна',!!problems.length||expired&&!planned&&tls,problems[0]||(expired?'Обновите сертификат.':'Проверьте вход по адресу панели и сохраните его в закладках.')]
 ]
 const path=[['Браузер',Monitor,false],...(nginx&&state.cloudflare.proxy?[['Cloudflare',Cloud,scenario==='dns']]:[]),[nginx?'Nginx':'Uvicorn',Server,installing||scenario==='port'||tls&&!!p.domain&&(scenario==='dns'&&!(nginx&&state.cloudflare.proxy)||!hostOk(p.domain))],['Панель',Lock,expired&&!planned&&tls||!!errors(portalEnabled?p:{...p,portal:false},'normal').length||statusSite&&!p.integrate]]
 const diagnostics=<div className="pd-checks">{checks.map(([name,value,warning,hint])=><details key={name}><summary data-warning={warning}><i/>{name}<b>{value}</b><ChevronDown size={14}/></summary><p>{hint}</p></details>)}</div>
 return <div className="pd">
 <div className="pd-status">
  <div className="pd-host"><Globe size={21}/><div><small>Адрес панели</small><b>{now}</b></div><button title="Скопировать адрес" aria-label="Скопировать адрес" onClick={async()=>{try{await navigator.clipboard.writeText(now);tell('Адрес скопирован')}catch{tell('Выделите адрес и скопируйте вручную')}}}><Copy size={15}/></button></div>
  <div><small>Публикация</small><b>{modes[current.mode]}</b></div>
  <div><small>Сертификат</small><b>{current.mode==='http'?'Без HTTPS':certs[current.ssl]}</b></div>
  <div className="pd-health" data-bad={bad||current.mode==='http'}>{bad||current.mode==='http'?<AlertTriangle size={16}/>:<CheckCircle2 size={16}/>}{bad?examples[scenario]:current.mode==='http'?'Без шифрования':'Доступна'}</div>
 </div>
 <details className="pd-access"><summary>Адреса подключения</summary>
 {[[ 'В браузере',now],['На сервере',(current.mode==='uvicorn'?'https':'http')+'://127.0.0.1:'+current.backend+'/'],...(portalEnabled&&current.portal?[[enabled?'Портал':'Портал · не подтверждён',portal(current)]]:[]),...(current.integrate&&scenario==='status'&&current.domain===initial?[['StatusOpenVPN',address({...current,path:'/status'})]]:[])].map(([label,url])=><div key={label} className="pd-line"><span>{label}</span><b>{url}</b><button aria-label={'Скопировать · '+label} onClick={async()=>{try{await navigator.clipboard.writeText(url);tell('Адрес скопирован')}catch{tell('Выделите адрес и скопируйте вручную')}}}><Copy size={15}/></button></div>)}
 </details>
 <div className="pd-tabs"><nav>{Object.entries(tabs).map(([k,t])=><button key={k} aria-pressed={k===tab} onClick={()=>go(k)}>{t}{changed(k)&&' •'}{(k==='publish'&&(bad||problems.length>0)||k==='ddns'&&ddnsIssue||k==='cloudflare'&&(!nginx&&state.cloudflare.proxy||c.auto&&(+c.days<1||+c.days>90)))&&<span className="pd-flag" aria-label="Нужна проверка">!</span>}</button>)}</nav>
 <button className="pd-log" onClick={()=>show('history')}><History size={16}/>История · {journal.length}</button><label>Демо<select aria-label="Сценарий публикации" value={scenario} onChange={e=>{mode(e.target.value);tell('')}}>{Object.entries(examples).map(([k,t])=><option key={k} value={k}>{t}</option>)}</select></label></div>
 {tab==='publish'&&<section className="pd-flow">
 <div><h2><Workflow/>{changed('publish')?'Будущий маршрут':'Маршрут подключения'}</h2><button onClick={()=>show('setup')}>Выбрать сценарий <ArrowRight size={15}/></button></div>
 <div className="pd-route">{path.map(([name,Icon,warn],i)=><div key={name} data-warning={warn}><Icon size={17}/>{name}{warn?<AlertTriangle size={14}/>:<CheckCircle2 size={14}/>}</div>)}</div>
 </section>}
 {tab==='publish'&&<div className="pd-grid"><div className="pd-main"><section>
 <h2><Server/>Способ публикации</h2>{choices('mode',modes)}
 {nginx?<div className="pd-address">
 <div role="group" aria-label="Адрес панели" className="pd-seg" data-choice="address">
 <button aria-pressed={!p.withPath} disabled={p.integrate} onClick={()=>{rememberPath(normalizeAccessPathInput(p.path)||lastPath);patch({withPath:false,path:''})}}>Только домен</button>
 <button aria-pressed={p.withPath} onClick={()=>patch({withPath:true,path:p.path||lastPath})}>Домен с путём</button>
 </div>
 <div className={p.withPath?'pd-fields':''}>{field('domain','Домен панели',{placeholder:'panel.example.test'})}{p.withPath&&field('path','Путь к панели',{placeholder:'/admin'})}</div>
 <small aria-live="polite">{!hostOk(p.domain)?'Укажите домен без https://':p.withPath&&!normalizeAccessPathInput(p.path)?'Укажите путь, например /admin'+(p.integrate?'.':', или выберите «Только домен».'):<>Панель откроется по адресу <b>{address(p)}</b></>}</small>
 {toggle('integrate','Использовать существующий сайт',p.integrate?'Главная страница занята сайтом. Для панели нужен отдельный путь.':'Включите, если на этом домене уже работает сайт.')}
 {statusSite&&<div className="pd-info"><b>StatusOpenVPN обнаружен</b><small>{initial}/status/ · Этот путь занят. Разместите панель по другому пути на том же сайте.</small>
 {!p.integrate&&<button onClick={()=>patch({integrate:true,withPath:true,path:'/admin',autoInclude:true})}>Подключить по /admin</button>}</div>}
 {p.integrate&&toggle('autoInclude',statusSite?'Интеграция со StatusOpenVPN':'Встроить в конфигурацию Nginx',p.autoInclude?'Перед изменением будет создана резервная копия. Остальные разделы сайта сохранятся.':'Файл настроек будет создан отдельно. Подключите его вручную до проверки входа.')}
 </div>:<div className="pd-fields">{tls?field('domain','Домен панели',{placeholder:'panel.example.test'}):<label className="pd-field">IP сервера<input readOnly value={serverIp}/></label>}{field('backend',tls?'Порт HTTPS':'Порт HTTP',{inputMode:'numeric'})}</div>}
 {nginx&&scenario==='absent'&&<p className="pd-info">Nginx не установлен. При публикации он будет установлен автоматически.</p>}
 {tls?<><h2><Lock/>Сертификат</h2>{choices('ssl',certs)}
 {p.ssl==='le'?<>{reuse&&<div className="pd-info"><b>Найден сертификат Let’s Encrypt</b><small>{initial} · Используем действующий сертификат без повторного выпуска.</small></div>}{field('email','Почта для уведомлений · необязательно',{type:'email',placeholder:'admin@example.test'})}<small>Для выпуска и продления проверьте DNS и доступность порта 80.</small></>:p.ssl==='custom'?<><label className="pd-field">Найденные сертификаты<select value={p.cert===knownCert.cert&&p.key===knownCert.key?'le':p.cert==='/etc/ssl/panel.crt'&&p.key==='/etc/ssl/panel.key'?'local':'manual'} onChange={e=>patch(e.target.value==='le'?knownCert:e.target.value==='local'?{cert:'/etc/ssl/panel.crt',key:'/etc/ssl/panel.key'}:{cert:'',key:''})}><option value="local">Сертификат сервера · panel.crt</option><option value="le" disabled={p.domain!==initial||scenario==='expired'}>{initial} · Let’s Encrypt</option><option value="manual">Указать пути вручную</option></select></label><div className="pd-fields">{field('cert','Файл сертификата')}{field('key','Файл ключа')}</div></>:<p className="pd-warn">Браузер может показать предупреждение о доверии к сертификату.</p>}</>:<p className="pd-warn">Панель откроется по IP сервера. Домен не используется. HTTP не шифрует соединение. Не передавайте данные входа по открытой сети.</p>}
 {nginx&&<><details open={advanced||problems.some(x=>x.startsWith('Порт')||x.startsWith('Допустимые'))} onToggle={e=>expand(e.currentTarget.open)}><summary>Дополнительные настройки · порты</summary><div className="pd-fields ports">{field('backend','Приложение')}{field('https','HTTPS')}{field('http','HTTP')}</div></details>
 </>}
 {portalEnabled&&<>{toggle('portal','Клиентский портал',nginx?'Отдельный сайт для выдачи профилей.':tls?'Для панели и портала нужен сертификат на оба имени.':'Без шифрования на порту приложения.')}
 {p.portal&&<>{field('portalHost','Домен портала')}
 {p.portalHost!==suggestion&&<button className="pd-suggest" onClick={()=>patch({portalHost:suggestion})}>Подставить {suggestion}</button>}
 <small>{portalUrl(p)} · Создайте отдельную запись DNS для портала.</small>
 {tls&&p.ssl==='custom'&&<small>Проверьте, что сертификат покрывает и домен портала.</small>}
 {!nginx&&<p className="pd-warn">Адрес рассчитан, но готовность портала подтверждается только для Nginx.</p>}</>}</>}
 {!nginx&&<small>Путь к панели и Cloudflare доступны через Nginx.</small>}
 </section> <section><h2><Cloud/>Подключённые сервисы</h2><button className="pd-link" onClick={()=>go('ddns')}>DDNS · {provider[state.ddns.provider]} <ArrowRight/></button><button className="pd-link" onClick={()=>go('cloudflare')}>Cloudflare · {state.cloudflare.proxy?'Включён':'Отключён'}<ArrowRight/></button></section>
 <section><details><summary>Ручная настройка</summary><p>На сервере откройте мастер публикации из каталога установки панели. Сверьте домен, путь и порты с предварительным просмотром.</p><small>В демо команды сервера отключены.</small><code>sudo ./scripts/nginx-setup.sh</code><small>Проверяйте параметры перед применением.</small></details></section></div><div className="pd-side"><section><h2><ShieldCheck/>Проверка сайта</h2>
 <small>Предпросмотр · без сетевых запросов</small><strong>{address(p)}</strong>
 {diagnostics}
 <Button variant="outline" onClick={()=>show('check')}><RefreshCw size={15}/>Проверить сайт</Button></section>
 {current.mode!=='http'&&<section className="pd-cert"><h2><Lock/>Действующий сертификат</h2>
 <small>{current.domain} · {certs[current.ssl]}</small>
 <b>{expired?'Срок истёк':'До '+dateIn(days)+' · '+days+' дн.'}</b><progress value={days} max={90}/>
 {current.ssl==='le'?<><small>Автопродление · {days>30?dateIn(days-30):'требуется сейчас'}<br/>Последнее продление · {renewed?'сегодня':dateIn(-22)} · успешно</small>
 <Button variant="outline" onClick={()=>show('renew')}>Продлить сейчас</Button></>:<small>Замените сертификат вручную до окончания срока.</small>}</section>}
</div></div>}
 {tab==='ddns'&&<section><h2><Globe/>Динамический DNS</h2><p>Обновляет IP домена при смене адреса сервера. Адрес панели меняется отдельно.</p>
 {choices('provider',provider)}
 {d.provider==='duck'&&<small>Создайте отдельные имена DuckDNS для VPN и панели. Здесь укажите имя панели без .duckdns.org.</small>}
 {d.provider!=='none'&&<>
 <div className="pd-fields">{d.provider==='duck'?field('sub','Поддомен DuckDNS',{placeholder:'my-panel'}):<>{field('host','Домен No-IP')}{field('user','Логин')}</>}
 {field('secret',d.provider==='duck'?'Токен':'Пароль',{type:'password',autoComplete:'new-password',placeholder:d.configured?'Уже задан · оставить пустым':'Только тестовые данные'})}</div>
 {toggle('timer','Обновлять каждые 5 минут',ddnsHost(d))}
 <div className="pd-inline"><Button variant="outline" disabled={changed(tab)} onClick={update}>Обновить сейчас</Button><Button disabled={changed(tab)} variant="outline" onClick={()=>{set({...draft,publish:{...p,domain:ddnsHost(d)}});go('publish')}}>Подставить в публикацию</Button></div></>}</section>}
 {tab==='cloudflare'&&<section><h2><Cloud/>Cloudflare</h2><p>Для домена панели с включённым проксированием в Cloudflare.</p>
 {toggle('proxy','Учитывать реальный IP клиента','Для журнала входов и ограничений по адресам.',!enabled)}
 {toggle('lock','Доступ только через Cloudflare','Закроет прямой публичный доступ к панели. Сохраните резервный способ входа.',!enabled||!c.proxy)}
 {toggle('auto','Обновлять списки IP автоматически','Диапазоны адресов Cloudflare.',!enabled||!c.proxy)}
 {c.auto&&field('days','Интервал в днях · от 1 до 90',{type:'number',min:1,max:90})}
 <div className="pd-inline"><Button variant="outline" disabled={!enabled||!c.proxy||changed(tab)} onClick={update}>Обновить сейчас</Button><small>{stamp[tab]?'Последнее обновление · '+stamp[tab]:'Обновлений в этом сеансе нет'}</small></div></section>}
 <footer><div aria-live="polite">{issue||notice||(changed(tab)?'Есть несохранённые изменения':renewal?'Требуется обновить сертификат':'Демо · изменения действуют до перезагрузки')}</div>
 {changed(tab)&&<Button variant="outline" onClick={()=>{set({...draft,[tab]:state[tab]});tell('')}}>Отменить</Button>}
 <Button disabled={!!issue||(!changed(tab)&&!renewal&&!(tab==='publish'&&installing))} onClick={()=>show(renewal?'renew':'review')}>{renewal?'Обновить сертификат':tab==='publish'?'Проверить изменения':'Сохранить'}</Button></footer>
 <Dialog open={!!popup} onOpenChange={x=>{if(!x&&popup!=='running'){if(pending)rollback('Отменено');else show('')}}}><DialogContent className={popup==='running'?'pd-dialog pd-running':'pd-dialog'}>
 <DialogHeader><DialogTitle>{{running:'Публикация панели',setup:'Сценарий настройки',history:'История изменений',renew:'Продление сертификата',pending:'Подтвердите доступ',login:'Проверка входа'}[popup]||(popup==='failure'?'Изменения не применены':popup==='check'?'Проверка сайта':tabs[tab]+' · проверка изменений')}</DialogTitle><DialogDescription>Имитация в демо. Запросы к серверу и внешним сервисам отключены.</DialogDescription></DialogHeader>
 {popup==='running'?<><strong>{address(p)}</strong><progress value={stage+1} max={steps.length}/><p role="status">{stage+1} из {steps.length} · {steps[stage]}</p><small>Дождитесь завершения. Затем проверьте вход по новому адресу.</small></>:popup==='setup'?<div className="pd-presets">{presets.map(([label,hint],i)=><button key={label} onClick={()=>preset(i)}><div><b>{label}</b><p>{hint}</p></div><ArrowRight size={16}/></button>)}</div>
 :popup==='history'?<div className="pd-journal">{!journal.length&&<p>В этом сеансе ещё нет изменений.</p>}{journal.map(({time,title,result,changes},i)=><details key={i} open={i===0}><summary>{title} · {result}</summary><p>{time} · Администратор демо</p>{changes.map(([k,a,b])=><div key={k} className="pd-line"><span>{k}</span><b>{a}{a&&b?' → ':''}{b}</b></div>)}</details>)}</div>
 :popup==='renew'?<><strong>{now}</strong><p>Запросить новый сертификат Let’s Encrypt для действующего домена? Изменения в черновике не применятся.</p></>
 :pending?<><strong>{tab==='publish'?address(p):now}</strong><progress value={seconds} max={120}/><b>До автоматического отката · {seconds} с</b>
 <p>{popup==='login'?'Вход в тестовую панель выполнен. Подтвердите доступ, чтобы сохранить настройки.':'Проверьте вход по указанному адресу. Если закрыть окно или не подтвердить вход вовремя, прежние настройки восстановятся.'}</p>
 <small>Предыдущий адрес · {now}</small></>
 :popup==='check'?<>{diagnostics}<strong>{address(p)}</strong>{[...problems,...(renewal?['Срок сертификата истёк. Обновите его до входа по HTTPS.']:[])].map(x=><p key={x}>{x}</p>)}{!problems.length&&!renewal&&<p>Параметры прошли локальную проверку. Файлы и доступность сервера нужно проверить при публикации.</p>}</>:popup==='failure'?<p>Сервер не подтвердил операцию. Сохранённые параметры не изменены. Переключите сценарий на штатный и повторите.</p>:<>
 {!diff.length&&<p>Активные параметры не изменились. Проверьте скрытые поля или отмените правки.</p>}
 {diff.map(([k,a,b])=><div key={k} className="pd-line"><span>{k}</span><b>{a?a+' → '+b:b}</b></div>)}
 {tab==='publish'&&nginx&&p.integrate&&!p.autoInclude&&<p className="pd-warn">Для входа потребуется вручную подключить файл конфигурации к сайту.</p>}
 {tab==='publish'&&nginx&&<details><summary>Предпросмотр Nginx</summary><div className="pd-config">HTTPS · {p.domain}:{p.https}<br/>Путь · {normalizeAccessPathInput(p.path)||'/'}<br/>Приложение · 127.0.0.1:{p.backend}<br/>HTTP · {p.http}<br/>Портал · {portal(p)}</div></details>}
 {tab==='publish'&&<><p>Смена адреса может прервать сеанс. Сохраните новый адрес и проверьте ссылки в Telegram и закладках.</p>
 {!nginx&&<p className="pd-warn">Cloudflare отключится.{portalEnabled&&p.portal?' Готовность портала останется неподтверждённой.':''}</p>}</>}
 {tab==='publish'&&portalEnabled&&current.portal&&!p.portal&&<p className="pd-warn">Клиенты потеряют доступ к порталу выдачи профилей.</p>}
 {tab==='cloudflare'&&state.cloudflare.proxy&&!c.proxy&&<p className="pd-warn">Панель перестанет учитывать IP клиента из Cloudflare. Ограничение прямого доступа и обновление диапазонов будут отключены.</p>}
 {tab==='cloudflare'&&c.lock&&<p className="pd-warn">Прямой доступ по публичному IP будет закрыт. Проверьте проксирование домена.</p>}
 {tab==='ddns'&&<p>Секреты в демо не сохраняются. Изменения DDNS не публикуют панель автоматически.</p>}</>}
 {popup!=='running'&&<DialogFooter>{pending?<><Button variant="outline" onClick={()=>rollback('Отменено')}>Откатить</Button><Button onClick={apply}>{popup==='login'?'Подтвердить доступ':'Открыть в демо'}</Button></>:<><Button variant="outline" onClick={()=>show('')}>{popup==='review'?'Назад':'Закрыть'}</Button>{popup==='review'&&<Button disabled={!diff.length} onClick={apply}>Применить в демо</Button>}{popup==='renew'&&<Button onClick={renew}>Продлить в демо</Button>}</>}</DialogFooter>}
 </DialogContent></Dialog>
 </div>
}
