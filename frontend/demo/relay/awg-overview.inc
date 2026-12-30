import {LayoutDashboard,Activity,Network,ArrowUpRight,ArrowDown,ArrowUp,Server,Clock3,History,GitBranch} from 'lucide-react'
import {Link} from 'react-router-dom'

function AwBackup({health}){
 return <section className="aw-pre"><strong>{health.node_name} · последняя копия панели с AWG</strong>
 <span>Вчера в 03:15 · конфигурация, ключи и клиентские профили. Локальная статистика хранится отдельно.</span>
 <Link to="/settings/backup">Открыть резервные копии →</Link></section>
}

function AwNetwork({i,health,status}){
 const env=status.services_env,k=i?'VPN':'AZ', count=status.client_counts[i?'vpn':'antizapret']
 const samples=i?[5,7,3,4,3,6,9,12,10,14,9,12,16,10,14,15,12,20,17,14,11,15,8,7]:[3,4,6,4,7,4,5,9,14,13,16,11,15,10,13,9,7,11,14,10,14,18,14,16]
 const [hour,focus]=useState(null)
 const total=samples.reduce((a,b)=>a+b,0)
 const scale=(i?0.34:0.19)*(health.node_id===2 ? 0.66:1)
 const volume=hour===null?total:samples[hour]
 return <section className="aw-box aw-tunnel">
 <header><h2>{i?<Network/>:<Shield/>}{i?'Полный VPN':'AntiZapret'}</h2><span className="aw-ok">{health.online[i]} из {count} онлайн</span></header>
 <p>{env[k+'_IFACE']} · UDP {env[k+'_PORT']} · {env[k+'_SUBNET']}</p>
 <div className="aw-vol"><span><ArrowDown/>{(volume*scale).toFixed(1)} ГБ</span><span><ArrowUp/>{(volume*scale*.21).toFixed(1)} ГБ</span><small>{hour===null?'За 24 часа':(24-hour)+' ч назад'}</small></div>
 <div className="aw-plot" onMouseLeave={()=>focus(null)} onBlur={()=>focus(null)} role="group" aria-label="Трафик за 24 часа">
 {samples.map((v,j)=><button type="button" aria-label={(24-j)+' ч назад, получено '+(v*scale).toFixed(1)+' ГБ'} key={j} onFocus={e=>{if(e.target.matches(":focus-visible"))focus(j)}} onMouseEnter={()=>focus(j)} onClick={()=>focus(j)} style={{height:(v*4.6)+'%'}} data-hot={hour===j}/>)}</div>
 </section>
}

function AwDesk({health:h,status,go,lost,simulate}){

 const [checked,check]=useState(false)
 const [updated,mark]=useState(!!window.awUpdated?.[h.node_id])
 useEffect(()=>{const done=()=>mark(!!window.awUpdated?.[h.node_id]);window.addEventListener('aw-updated',done);return()=>window.removeEventListener('aw-updated',done)},[h.node_id])
 const unavailable=h.unknown||lost||!status
 const changed=h.affected.length
 return <div className="aw-desk">
 <div className="aw-line"><Link to="/?protocol=amneziawg2">Клиенты AWG 2.0 <ArrowUpRight/></Link>
 <button onClick={()=>simulate(!lost)} aria-pressed={lost}>{lost?'Вернуть данные':'Демо · потеря связи'}</button></div>
 {unavailable?<div className="aw-pre" role="status"><strong>Нет ответа от узла «{h.node_name}»</strong><span>Состояние служб, трафик и маршруты неизвестны.</span></div>:<>
 <div className="aw-nets">{[0,1].map(i=><AwNetwork key={i} i={i} health={h} status={status}/>)}</div>
 <div className="aw-line aw-remind"><div><strong>{changed?'Нужно обновить профили · '+changed:'Маршруты актуальны'}</strong>
 <p>{changed?'Изменились сети AntiZapret. Полный VPN не затронут.':h.reissue.length?'Передайте новые профили · '+h.reissue.join(', '):'Список сетей совпадает с профилями.'}</p></div><button onClick={()=>go('routes')}>{changed?'Сравнить сети':'Маршруты'} →</button></div>
 </>}
 <div className="aw-nets">
 <section className="aw-box"><header><h2><Activity/>Диагностика</h2><small>{unavailable?'Нет связи':'6 из 6'}</small></header>
 {['Модуль ядра','Интерфейс AntiZapret','Интерфейс VPN','Сбор статистики','Удаление по сроку','Интеграция с AntiZapret'].map((x,i)=><div className="aw-row" key={x}>{x}<span className={unavailable?'':'aw-ok'}>{unavailable?'Нет данных':i===0?'Загружен':i===5?'Проверена':'Работает'}</span></div>)}
 </section>
 <section className="aw-box"><header><h2><Server/>Узлы и HA</h2><Link to="/nodes">Инфраструктура ↗</Link></header>
 {h.pool.map(n=><div key={n.id} className="aw-row"><div>{n.name}<small>{n.group?n.group+' · '+(n.role==='primary'?'основной':'реплика'):'Отдельный узел'}</small></div><span>{unavailable&&n.id===h.node_id?'Нет данных':n.state}</span></div>)}
 <div className="aw-row"><h2><GitBranch/>Версия слоя</h2><button disabled={unavailable} onClick={()=>check(true)}>Проверить</button></div>
 <p role="status">{unavailable?'Сравнение недоступно':updated?'Демо · установлена актуальная сборка от 29.12':checked?'Демо · установлена сборка от 21.12, на GitHub доступна от 29.12. Выберите «Обновить слой».':'Демо · установлена сборка от 21.12'}</p></section>
 </div>
 {!unavailable&&<div className="aw-nets">
 <details className="aw-box"><summary><History/>Последние подключения · {h.sessions.length}</summary>
 {h.sessions.map((name,i)=><div key={name} className="aw-row"><div>{name}<small>192.0.2.{10+i} · Россия · {i%2?'Казань · Орион':'Москва · Спектр'}</small></div>{2+i*4} мин назад</div>)}</details>
 <details className="aw-box"><summary><Clock3/>Временные профили · {h.temporary.length}</summary>
 {h.temporary.map((name,i)=><div className="aw-row" key={name}>{name}<span>Осталось {i?6:2} ч</span></div>)}</details>
 </div>}
 </div>
}
