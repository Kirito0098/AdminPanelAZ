import {useState} from 'react'
import {Activity,ArrowRight,Lightbulb} from 'lucide-react'

export const categories=[
 ['Протоколы и сеть','openvpn wireguard amneziawg awg2 routing antizapret_config warper cidr_scheduler wg_policy_sync'],
 ['Клиенты и абоненты','clients_page user_provisioning user_messaging client_portal unlock_codes qr_downloads traffic_sync access_expiry user_reminders'],
 ['Инфраструктура','nodes proxy_nodes node_ssh_transport node_health node_sync_reconcile cert_sync key_rotation'],
 ['Доступ и безопасность','security user_management vpn_network active_web_sessions action_logs'],
 ['Наблюдение','logs_dashboard server_monitor resource_monitor resource_metrics panel_resource_metrics connection_history alert_rules noc_reports'],
 ['Интеграции','telegram telegram_widgets cloudflare_ips_update'],
 ['Обслуживание','edit_files backups maintenance diagnostics_tests system_updates panel_ops nightly_idle_restart runtime_backup_cleanup retention']
].map(([title,keys])=>({title,keys:keys.split(' ')}))

export const risks=['Абоненты и доступ','Работа панели','Интерфейс']
export function risk(key){
 if(['user_provisioning','user_messaging','client_portal','unlock_codes','qr_downloads','traffic_sync','access_expiry','wg_policy_sync','security','user_management','vpn_network','telegram','user_reminders'].includes(key))return 0
 return ['clients_page','logs_dashboard','server_monitor','diagnostics_tests'].includes(key)?2:1
}
const optional={
 telegram:['telegram_widgets','alert_rules','user_reminders','noc_reports'],
 nodes:['node_health','node_sync_reconcile','key_rotation','node_ssh_transport'],
 openvpn:['cert_sync'],routing:['cidr_scheduler'],vpn_network:['cloudflare_ips_update'],
 logs_dashboard:['resource_metrics','connection_history','traffic_sync']
}
export function Relations({item,dependencies,values,jump,label,hint}){
 const k=item.key
 const children=Object.keys(dependencies).filter(id=>dependencies[id].includes(k))
 const groups=[['Нужны для работы',dependencies[k]||[]],['Зависят от функции',[...children,...Object.keys(dependencies).filter(id=>dependencies[id].some(dep=>children.includes(dep)))]],['Связаны по назначению',Array.from(new Set([...(optional[k]||[]),...Object.keys(optional).filter(id=>optional[id].includes(k))]))]]
 return <div className="fm-rel"><div className="fm-branch"><b>При отключении</b><small>{hint}</small></div>
 {groups.map(([title,keys])=>keys.length>0&&<div className="fm-branch" key={title}><b>{title}</b>{keys.map(id=><button key={id} onClick={()=>jump(id)}><i data-on={values[id]}/>{label(id)}<ArrowRight size={13}/></button>)}{title==='Зависят от функции'&&<small>Отключатся вместе с этой функцией.</small>}{title==='Связаны по назначению'&&<small>Останутся в текущем состоянии. Часть возможностей может стать недоступна.</small>}</div>)}
 {item.resource_savings&&<small>{item.resource_savings}</small>}<code>{item.env_key}</code></div>
}
export function Advice({values:v,context:c,jump}){
 const tips=[]
 if(v.telegram&&!c.token)tips.push(['telegram','Для бота не задан токен. Укажите его в Telegram.'])
 if(v.node_health&&!c.remote)tips.push(['node_health','Удалённых узлов нет. Проверьте, нужен ли опрос.'])
 if(!v.traffic_sync&&c.limits)tips.push(['traffic_sync','Есть лимиты трафика. Для их контроля включите сбор статистики.'])
 if(v.cloudflare_ips_update&&!c.proxy)tips.push(['cloudflare_ips_update','Проксирование Cloudflare выключено. Проверьте, нужно ли обновлять списки IP.'])
 if(!v.telegram&&v.telegram_widgets)tips.push(['telegram_widgets','Виджеты не будут работать без Telegram.'])
 if(!v.telegram&&(v.alert_rules||v.noc_reports))tips.push(['telegram','Доставка отчётов и оповещений через Telegram недоступна.'])
 if(!v.access_expiry&&v.user_provisioning)tips.push(['access_expiry','Доступ абонентов не закроется автоматически по истечении срока.'])
 if(v.node_health&&!v.nodes)tips.push(['node_health','Опрос узлов включён, а раздел управления узлами выключен.'])
 return <section className="fm-tips"><h2><Lightbulb size={17}/>Рекомендации · {tips.length}</h2>
 {tips.length?tips.map(([key,text],i)=><button onClick={()=>jump(key)} key={i}>{text}<span>Проверить функцию <ArrowRight size={13}/></span></button>):<small>В проверенных сочетаниях конфликтов нет.</small>}</section>
}
export function Metrics({session,items,values}){
 const [week,range]=useState(false),[cpu,metric]=useState(false)
 const {ram,load,before}=session
 const series=week?[6,8,7,9,13,7,10,9,15,12,9,6,8,9,7,10,9,8,10,14,9,7,8,9,12,10,8,10]:[8,7,7,5,4,4,6,7,10,12,9,10,11,8,7,12,13,14,9,10,8,7,9,10]
 const points=series.map((n,i)=>[i*240/(series.length-1),cpu?load+(n-10)*.6:ram+Math.round(9*Math.sin(i*1.6)+2*(n-10))])
 points.at(-1)[1]=cpu?load:ram
 const min=Math.min(...points.map(p=>p[1]))-2,max=Math.max(...points.map(p=>p[1]))+2
 const line=points.map(([x,y])=>x+','+(61-56*(y-min)/(max-min))).join(' ')
 return <section className="fm-stats"><h2><Activity size={17}/>Ресурсы панели</h2>
 <div className="fm-pick">{['24 ч','7 дней'].map((t,i)=><button key={t} aria-pressed={week===!!i} onClick={()=>range(!!i)}>{t}</button>)}</div>
 <div className="fm-pick">{['RAM · '+ram+' МБ','CPU · '+load+'%'].map((t,i)=><button key={t} aria-pressed={cpu===!!i} onClick={()=>metric(!!i)}>{t}</button>)}</div>
 <svg role="img" aria-label={'Пример динамики '+(cpu?'CPU':'RAM')+' за '+(week?'неделю':'сутки')} viewBox="0 0 240 68"><path d="M0 10H240 M0 34H240 M0 58H240" stroke="currentColor" opacity=".12"/><polygon points={'0,68 '+line+' 240,68'} fill="var(--hot)" opacity=".09"/><polyline fill="none" stroke="var(--hot)" strokeWidth="2" points={line}/></svg>
 <small>{week?'7 дней':'24 часа'} · {Math.round(min+2)}–{Math.round(max-2)} {cpu?'%':'МБ'} · пример</small>
 {before&&<div className="fm-before"><b>До и после перезапуска</b><small>RAM {before.ram} → {ram} МБ · CPU {before.load} → {load}%</small></div>}
 <details><summary>Фоновые задачи</summary><small>Пример CPU после последнего запуска</small>{[['traffic_sync',2.4],['node_health',1.2],['cidr_scheduler',0.6]].map(([k,n])=><div className="fm-level" key={k}>{items.find(x=>x.key===k).label}<b>{(session.running||values)[k]?n+'%':'Выкл.'}</b></div>)}</details></section>
}
export function Compare({presets,items,pick}){
 const [all,show]=useState(false)
 const keys=Object.keys(presets)
 return <><div className="fm-matrix"><div><b>Функция</b>{keys.map(k=><button key={k} aria-label={presets[k].label} onClick={()=>pick(k)}><span>{presets[k].label}</span><b>{k==='home'?'Дом':k==='panel_only'?'Панель':'Бизнес'}</b></button>)}</div>
 {items.filter(x=>all||['user_provisioning','client_portal','traffic_sync','resource_monitor','telegram','alert_rules','node_health','openvpn','access_expiry'].includes(x.key)).map(x=><div key={x.key}><span>{x.label}</span>{keys.map(k=>{
 const p=presets[k],locked=p.required.includes(x.key),v=locked||p.toggles[x.key]
 return <span data-on={v} key={k}>{locked?'Обяз.':v===undefined?'—':v?'Вкл.':'Выкл.'}</span>
 })}</div>)}</div>
 <small>«—» сохраняет текущий выбор. Обязательные функции защищены от отключения. Выберите заголовок для проверки сценария.</small>
 <button className="fm-link" onClick={()=>show(!all)}>{all?'Только основные':'Все функции · '+items.length}</button></>
}
