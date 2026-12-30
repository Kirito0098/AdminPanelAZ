import {useState} from 'react'
import {Link} from 'react-router-dom'
import {Archive,ArrowUpRight,BookOpen,Check,ChevronDown,Download,FileKey,History,LockKeyhole,RefreshCw,Route,Search,SlidersHorizontal,Terminal} from 'lucide-react'
import {Button} from '@/components/ui/button'

function Facts({rows}){
 return <dl className="aw-facts">{rows.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value??'—'}</dd></div>)}</dl>
}
export function Profile({profile,preview,created,reload,busy}){
 return <div className="aw-panels">
 <div className="aw-nets">
 <section className="aw-box"><header><h2><FileKey/>Действующий профиль</h2>
 <Button variant="outline" size="sm" disabled={busy} onClick={reload}><RefreshCw/>Перечитать</Button></header>
 {profile?.preset||preview.length?<Facts rows={[['Пресет',profile?.preset],['Шаблон',profile?.template],['Отпечаток',profile?.fp],['Хост',profile?.host],['MTU',profile?.mtu],['Создан',created]]}/>:<p>Профиль на узле ещё не создан.</p>}</section>
 <section className="aw-box"><header><h2><SlidersHorizontal/>Параметры на узле</h2><small>Без I-пакетов</small></header>
 {preview.length?<Facts rows={preview}/>:<p>Узел не передал параметры.</p>}
 <div className="aw-note"><strong><LockKeyhole/>Только просмотр</strong><p>Панель временно блокирует смену профиля. Если настройки клиента и сервера разойдутся, подключение прервётся.</p></div>
 </section></div></div>
}

export function Copies({health,download,busy}){
 return <div className="aw-panels"><div className="aw-nets">
 <section className="aw-box"><header><h2><Archive/>Экспорт AWG 2.0</h2><small>{health.node_name}</small></header>
 <p>Данные выбранного узла без локальной статистики.</p>
 <ul>{['Серверные настройки и ключи','Клиентские профили','Сроки действия временных профилей'].map(x=><li key={x}><Check/>{x}</li>)}</ul>
 <footer><Button size="sm" disabled={busy} onClick={download}><Download/>{busy?'Подготовка…':'Скачать пример'}</Button><small>В демо только TXT без ключей</small></footer></section>
 <section className="aw-box"><header><h2><History/>Восстановление из копии панели</h2></header>
 <p>Для отката выберите архив с компонентом AWG 2.0.</p>
 <Facts rows={[[ 'Последняя копия','Вчера, 03:15'],['Узел',health.node_name],['AWG 2.0','Включён в архив']]}/>
 <footer><Button size="sm" variant="outline" asChild><Link to="/settings/backup">Резервные копии панели <ArrowUpRight/></Link></Button></footer></section>
 </div></div>
}

export function Changes({result,applied,send,busy,readonly,refresh,apply,error}){
 const [query,search]=useState('')
 const [only,filter]=useState(true)
 const all=result?.clients??[]
 const needs=all.filter(x=>x.changed||x.error)
 const limited=only&&needs.length>0
 const rows=(limited?needs:all).filter(x=>x.name.toLowerCase().includes(query.trim().toLowerCase()))
 const count=all.filter(x=>x.changed&&!x.error).length
 return <div className="aw-panels"><section className="aw-box">
 <header><div><h2><Route/>Маршруты AntiZapret</h2>
 <p>Меняются сети в клиентских профилях. Полный VPN, ключи и адреса клиентов сохранятся.</p></div>
 <div className="aw-buttons"><Button size="sm" variant="outline" disabled={busy} onClick={refresh}><RefreshCw/>Проверить</Button>
 <Button size="sm" disabled={!count||busy||readonly||error} onClick={apply}>Обновить маршруты</Button></div></header>
 {send.length>0&&<div className="aw-note"><strong><Check/>Передайте новые файлы .vpn или QR-коды</strong><p>{send.join(' · ')}</p></div>}
 {applied&&<p role="status">Обновлено {applied.updated} из {applied.total} · Ошибок {applied.failed}</p>}
 {result&&<><div className="aw-summary" aria-live="polite">
 <span>Профили <b>{all.length}</b></span><span>Требуют обновления <b>{count}</b></span><span>Без изменений <b>{result.summary.unchanged}</b></span><span>Ошибки <b>{result.summary.failed}</b></span><span>Сети <b>{result.routes?.length??0}</b></span></div>
 <div className="aw-filters"><label><Search/><input type="search" aria-label="Поиск по клиентам" placeholder="Поиск по клиентам" value={query} onChange={e=>search(e.target.value)}/></label>
 {needs.length>0&&<label><input type="checkbox" checked={limited} onChange={e=>filter(e.target.checked)}/>Только изменения и ошибки</label>}</div>
 {query&&count>0&&<p>Поиск фильтрует список. Обновление затронет все профили с изменениями ({count}).</p>}<div className="aw-list">{rows.map(c=><details key={c.name} open={limited&&rows.length<=3} className="aw-client">
 <summary><b>{c.name}</b><span>{c.error?'Ошибка':c.changed?'Обновится':'Актуален'}</span><ChevronDown/></summary>
 {c.error?<p role="alert">{c.error}</p>:c.changed?<div className="aw-diff">{c.added.map(x=><code key={'+'+x}>+ {x}</code>)}{c.removed.map(x=><code key={'-'+x} className="minus">− {x}</code>)}</div>:<p>Список сетей совпадает с текущим.</p>}</details>)}
 {!rows.length&&<p>{query?'Клиент не найден. Попробуйте другое имя.':'Профилей AntiZapret нет.'}</p>}</div></>}
 {!result&&busy&&<p>Проверяем профили…</p>}
 {readonly&&<p>Для применения выберите основной узел HA.</p>}
 </section></div>
}

export function Guide({install,update,go,example}){
 const topics=[
 ['Как выдать профиль клиенту?','В «Клиентах» откройте AWG 2.0. Выберите профиль AntiZapret для отдельных сетей или полный VPN. Для временного доступа задайте срок при создании. Там же можно заблокировать клиента.', '/?protocol=amneziawg2','Клиенты AWG 2.0'],
 ['Что делать после обновления списков?','Сравните сети, обновите затронутые профили и передайте их владельцам для повторного импорта.','routes','Сравнить маршруты'],
 ['Как работает синхронизация HA?','Установите AWG 2.0 на каждом участнике. Изменения вносите на основном узле. Панель переносит настройки и профили на реплики. Статистика каждого узла остаётся локальной.','/nodes','Инфраструктура'],
 ['Где смотреть подключения и трафик?','На обзоре видны последние подключения. Для подробной проверки откройте мониторинг и выберите AWG 2.0.','/monitoring?tab=traffic','Трафик'],
 ['Почему нельзя изменить профиль?','Пока сервер и клиенты могут получить разные параметры, панель разрешает только просмотр.','obfuscation','Текущий профиль'],
 ['Как восстановить настройки?','Откройте копию панели с компонентом AWG 2.0. Скачиваемый в демо пример для восстановления не подходит.','backup','Резервная копия'],
 ['Чем отличаются AWG 2.0 и AZ-WARP?','AWG 2.0 создаёт VPN-профили отдельно от штатного AmneziaWG. AZ-WARP направляет выбранный трафик через Cloudflare и настраивается на каждом узле отдельно.','/protocols/warper','AZ-WARP']
 ]
 return <div className="aw-panels"><div className="aw-nets aw-guide">
 <section className="aw-box"><header><h2><BookOpen/>Частые вопросы</h2></header>
 {topics.map(([title,body,target,label],i)=><details key={title} open={i===0}><summary>{title}<ChevronDown/></summary><p>{body}</p>
 {target.startsWith('/')?<Link to={target}>{label} ↗</Link>:<button onClick={()=>go(target)}>{label} →</button>}</details>)}</section>
 <section className="aw-box"><header><h2><Terminal/>Установка и обновление</h2></header>
 <p>Базовую установку AntiZapret и перезагрузку узла выполняют через SSH. Для AWG 2.0 в панели есть отдельный мастер.</p>
 <Button variant="outline" size="sm" onClick={()=>go('overview')}>Проверить состояние узла</Button>
 {example}<details><summary>Команды проекта для SSH<ChevronDown/></summary>
 <p>Первая установка</p><pre>{install}</pre><p>Обновление с сохранением профиля</p><pre>{update}</pre></details>
 </section></div></div>
}
