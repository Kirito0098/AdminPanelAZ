import {useEffect,useRef,useState} from 'react'
import {Link,useLocation,useNavigate} from 'react-router-dom'
import {Activity,ArrowRight,X} from 'lucide-react'

const fleet=window.fleet
const resultLabels={ok:'Успешно',error:'Проблема',unknown:'Нет данных'}
const actions={change:'Настройки',check:'Проверки',ha:'Группы HA',service:'Обслуживание',update:'Обновления'}
export function FleetHistory(){
 const [filters,set]=useState({})
 const [selected,show]=useState(null)
 const events=fleet.events
 const fields=[['name','Все объекты',Object.fromEntries(events.map(e=>[e.name,e.name]))],['kind','Все действия',actions],['result','Все результаты',resultLabels]]
 const rows=events.filter(e=>fields.every(([key])=>!filters[key]||filters[key]===e[key]))
 return <section className="fl-box fo-history">
  <h2>История действий · {rows.length}</h2><p>За текущий сеанс демо</p>
  <div className="fo-controls">{fields.map(([key,title,options])=>
   <select key={key} aria-label={title} value={filters[key]||''} onChange={e=>set({...filters,[key]:e.target.value})}>
    <option value="">{title}</option>{Object.entries(options).map(([v,t])=><option key={v} value={v}>{t}</option>)}
   </select>)}
   {Object.values(filters).some(Boolean)&&<button onClick={()=>set({})}>Сбросить</button>}
  </div>
  {!rows.length&&<div className="fl-blank">{events.length?'По этим фильтрам событий нет.':'Проверьте маршрут в обзоре или связь с узлом. Результат появится здесь.'}</div>}
  {rows.map((e,i)=><div className="fl-event" key={i}><time>{new Date(e.at).toLocaleTimeString('ru-RU')}</time><b>{e.name}</b>
   <div className="fo-event-text">{e.action}
    {e.report?.filter(c=>c.result!=='ok').map((c,j)=><small key={j} data-result={c.result}>{c.name} · {c.reason||c.text}</small>)}
   </div>
   <div className="fo-event-result"><small data-result={e.result}>{resultLabels[e.result]}</small>
    {e.report&&<button onClick={()=>show(e)} aria-label={'Отчёт · '+e.action+' · '+new Date(e.at).toLocaleTimeString('ru-RU')}>Отчёт <ArrowRight size={13}/></button>}
   </div>
  </div>)}
  {selected&&<Popup title={selected.action} close={()=>show(null)}>
   <p>На момент проверки · {new Date(selected.at).toLocaleTimeString('ru-RU')} · {resultLabels[selected.result]}</p>
   {selected.report.map((c,i)=><section key={i} data-result={c.result}>
    <b>{c.name}</b><p>{c.text}</p>
   </section>)}
  </Popup>}
 </section>
}

const help={
 overview:['Обзор','Выберите маршрут для диагностики. Нажмите на проблему, чтобы открыть объект и проверить его параметры.','Счётчик подключений суммирует сеансы всех VPN-узлов. Один клиент может учитываться несколько раз.'],
 nodes:['VPN-узлы','Откройте строку для проверки связи, обновления агента или смены способа подключения. Активный узел определяет, где выполняются операции панели.','Отметьте несколько строк для групповой операции. Обслуживание в демо добавляет отметку без переноса клиентов.'],
 proxy:['Прокси','Прокси принимает подключения перед VPN. IP назначения определяет, куда они попадут. Привязка для наблюдения не меняет трафик.','Для каждого VPN выберите до восьми адресов OpenVPN. WG и AWG могут использовать первый адрес. Сохранение списка не меняет назначение прокси.'],
 ha:['HA-группы','Выберите свободные VPN-узлы в сети. Укажите общий домен и назначьте основной узел и резерв.','Перед синхронизацией сверьте направление копирования. Данные резерва заменяются. DNS настраивается отдельно. Проверка в демо не проверяет реальные записи.'],
 map:['Схема','Стрелки показывают направление от клиентов через прокси к VPN. Пунктир между узлами обозначает синхронизацию HA.','Выбор размещения панели меняет только схему. Оранжевый пунктир отдельного сервера показывает управление.'],
 history:['История','Фильтры по объекту, действию и результату работают вместе. Сброс фильтров сохраняет события. Перезагрузка демо очищает историю.'],
 settings:['Уведомления','В настройках Telegram задайте токен и выберите порог недоступности узла. В демо сообщения не отправляются.'],
 ssh:['Связь по SSH','Укажите адрес сервера, порт и пользователя. В демо используйте только вымышленные значения. Кнопка получения отпечатка возвращает тестовый пример.'],
 mtls:['Связь по mTLS','Для VPN-узла смена способа связи может вызвать краткий перерыв связи с агентом. Для прокси сертификаты устанавливаются отдельно.']
}
function Popup({title,close,children}){
 const ref=useRef(null)
 useEffect(()=>{const el=ref.current;el.showModal();return ()=>el.close()},[])
 return <dialog ref={ref} aria-label={title} className="fl-confirm fo-popup" onCancel={close}>
  <header><h3>{title}</h3><button onClick={close} aria-label="Закрыть"><X size={16}/></button></header>{children}
 </dialog>
}
export function FleetHelp({view}){
 const [topic,set]=useState(null)
 useEffect(()=>{
  const show=e=>set(e.detail.includes('node-ssh')?'ssh':e.detail.includes('proxy-agent')?'mtls':e.detail.includes('proxy.sh')?'proxy':view)
  window.addEventListener('fleet-help',show)
  return ()=>window.removeEventListener('fleet-help',show)
 },[view])
 return topic?<Popup title={help[topic][0]} close={()=>set(null)}>{help[topic].slice(1).map(t=><p key={t}>{t}</p>)}</Popup>:null
}
export function ProxyLinks(){
 return <nav className="fo-controls fo-links" aria-label="Связанные разделы">
  <Link to="/protocols/openvpn">OpenVPN <ArrowRight size={14}/></Link>
  <Link to="/monitoring?tab=connections">Подключения <ArrowRight size={14}/></Link>
  <Link to="/settings/modules">Модули панели <ArrowRight size={14}/></Link>
 </nav>
}
export function recommendation(n){
 if(n.stats.offline)return 'Проверьте связь с агентом'
 if(n.stats.unknown)return 'Обновите данные узла'
 if(n.routeIssue)return n.target?'Проверьте состояние VPN':'Проверьте IP назначения'
 if(n.stats.issue)return n.stats.proxy?'Проверьте прокси':'Проверьте службы в наблюдении'
 return 'Проверьте статус обслуживания'
}
function diagnose(n){
 const nodes=n.stats.proxy?[n,n.target]:[n]
 const checks=nodes.map((v,i)=>{
  if(!v)return {name:n.destination_ip||'Назначение',text:n.destination_ip?'Адрес вне списка VPN. Проверьте его вручную.':'Укажите адрес VPN в карточке прокси.',result:n.destination_ip?'unknown':'error'}
  const s=v.stats
  return {name:v.name,reason:s.issue||s.label,text:[s.proxy?'Прокси':'VPN',v.host,s.issue||s.label].join(' · '),result:s.offline||s.issue?'error':s.unknown?'unknown':'ok',node:v}
 })
 const vpn=nodes.at(-1)
 if(vpn?.ha){
  const ha=vpn.ha
  const unavailable=ha.unavailable||[]
  const text=unavailable.map(m=>(m.role==='primary'?'Основной':'Резервный')+' узел '+m.name+(m.status==='unknown'?' · нет данных':' недоступен')).join('. ')
  const result=unavailable.length?(unavailable.some(m=>m.status==='offline')?'error':'unknown'):ha.sync_status==='synced'?'ok':ha.sync_status==='failed'?'error':'unknown'
  checks.push({name:'HA · '+ha.group_name,ha:true,result,text:text||ha.syncError||(ha.awaiting?'Нужна первичная синхронизация':result==='ok'?'Синхронизировано':result==='error'?'Ошибка синхронизации':'Статус синхронизации неизвестен')})
 }
 const result=checks.some(c=>c.result==='error')?'error':checks.some(c=>c.result==='unknown')?'unknown':'ok'
 return {checks,result,path:n.stats.proxy?n.name+' → '+(vpn?.name||n.destination_ip||'нет назначения'):n.name}
}
export function Diagnostics({nodes,ui}){
 const routes=[...nodes.filter(n=>n.stats.proxy),...nodes.filter(n=>!n.stats.proxy&&!nodes.some(p=>p.target===n))]
 const [id,select]=useState('')
 const [report,set]=useState(null)
 const route=routes.find(n=>String(n.id)===id)||routes[0]
 const location=useLocation()
 const navigate=useNavigate()
 const handled=useRef(false)
 useEffect(()=>{
  if(new URLSearchParams(location.search).get('action')!=='diagnose'){
   handled.current=false
   return
  }
  if(!route||handled.current)return
  handled.current=true
  run()
  navigate('/nodes',{replace:true})
 },[location.search,route?.id])
 if(!route)return null
 function run(){
  const data=diagnose(route)
  fleet.record(route,'Проверка маршрута · '+data.path,data.result,'check',data.checks)
  set(data)
 }
 return <div className="fo-controls fo-diagnose">
  <select aria-label="Маршрут для проверки" value={route.id} onChange={e=>select(e.target.value)}>
   {routes.map(n=><option key={n.id} value={n.id}>{diagnose(n).path}</option>)}
  </select>
  <button onClick={run}><Activity size={15}/>Проверить маршрут</button>
  {report&&<Popup title={report.path} close={()=>set(null)}>
   <p>По данным демо · сетевые запросы к серверам не выполняются</p>
   {report.checks.map((c,i)=><section key={i} data-result={c.result}>
    <b>{c.name}</b><p>{c.text}</p>
    {c.result!=='ok'&&<button onClick={()=>c.ha?ui.setView('ha'):ui.open(c.node||route)}>{c.ha?'Открыть HA-группы':(c.node||route).stats.proxy?'Открыть прокси':'Открыть VPN-узел'} <ArrowRight size={14}/></button>}
    {c.node&&!c.node.stats.proxy&&c.node.status==='online'&&c.node.stats.issue&&<button onClick={()=>{set(null);ui.openServices(c.node)}}>Открыть службы <ArrowRight size={14}/></button>}
   </section>)}
   <p>Результат сохранён в истории · {resultLabels[report.result]}</p>
  </Popup>}
 </div>
}
