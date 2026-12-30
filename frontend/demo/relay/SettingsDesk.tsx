import {useEffect,useRef,useState} from 'react'
import {Link} from 'react-router-dom'
import {BookOpen,ChevronDown,ChevronRight,Search,Star,ShieldCheck,Server,SlidersHorizontal,Activity,X,ArrowLeft,Info,Layers} from 'lucide-react'
import {Dialog,DialogContent,DialogTitle,DialogDescription} from '@/components/ui/dialog'
import {useNode} from '@/context/NodeContext'
import {useAuth} from '@/context/AuthContext'

const sections=[
 ['Доступ и безопасность',ShieldCheck,['personal','users','security']],
 ['VPN и резервные копии',Server,['config_delivery','maintenance','backup']],
 ['Управление панелью',SlidersHorizontal,['vpn_network','modules','updates','panel_ops']],
 ['Наблюдение и поддержка',Activity,['monitoring','panel_notify','tests','support']]
]
const hints={
 personal:['Тема, пароль, Telegram и второй фактор','2fa totp passkey двухфакторная авторизация аккаунт ключи'],
 users:['Учётные записи, роли и права','администраторы логин доступ'],
 security:['Фильтр IP и блокировка попыток входа','безопасность белый список бан аудит webhook'],
 config_delivery:['Ссылки на файлы маршрутов','скачать конфиг маршруты ovpn'],
 maintenance:['Службы, профили клиентов и очистка данных','перезапуск openvpn wireguard хранение'],
 backup:['Создание и восстановление архивов','бэкап бекап backup восстановить копия'],
 vpn_network:['Домен, сертификат и Cloudflare','ssl tls nginx адрес сайта https'],
 modules:['Включение функций и сценарии нагрузки','модули отключить функции'],
 updates:['Проверка версии и установка обновлений','релиз версия github'],
 panel_ops:['Служба панели и сборка интерфейса','рестарт перезагрузка frontend'],
 monitoring:['Пороги нагрузки и правила оповещений','мониторинг алерты cpu ram диск'],
 panel_notify:['События в колокольчике и получатели','лента колокольчик уведомления'],
 tests:['Диагностика сервера, служб и сайта','тесты диагностика runbook'],
 support:['Обратная связь, Telegram и GitHub','донат помощь']
}
const normalize=s=>s.toLowerCase().replaceAll('ё','е').trim()
function organize(groups,term){
 const all=groups.flatMap(g=>g.items)
 const table=new Map(all.map(x=>[x.id,x]))
 const used=new Set(sections.flatMap(x=>x[2]))
 const extra=all.filter(x=>!used.has(x.id)).map(x=>x.id)
 return [...sections,['Другие разделы',SlidersHorizontal,extra]].map(([label,Icon,ids])=>{
  const items=ids.map(id=>table.get(id)).filter(Boolean).filter(item=>{
   const hay=normalize([label,item.label,item.description,...(hints[item.id]||[])].join(' '))
   return normalize(term).split(/\s+/).every(word=>hay.includes(word))
  })
  return {label,Icon,items}
 }).filter(g=>g.items.length)
}
const url=id=>'/settings/'+id
function SearchBox({term,set,root,shortcut=false}){
 const ref=useRef(null)
 useEffect(()=>{
  if(!shortcut)return
  function key(e){
   if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!e.target.closest('input,textarea,[contenteditable=true]')&&!document.querySelector('[role=dialog],dialog[open]')){
    e.preventDefault();ref.current?.focus()
   }
  }
  window.addEventListener('keydown',key)
  return ()=>window.removeEventListener('keydown',key)
 },[shortcut])
 return <div className="sh-search"><Search size={16}/><input ref={ref} aria-label="Поиск раздела настроек" placeholder="Поиск по настройкам" value={term}
 onChange={e=>set(e.target.value)} onKeyDown={e=>{
 if(e.key==='Escape'&&term){e.stopPropagation();set('')}
 if(e.key==='Enter'||e.key==='ArrowDown'){e.preventDefault();const link=root.current?.querySelector('a[data-setting]');if(e.key==='Enter')link?.click();else link?.focus()}
 }}/>
 {term?<button aria-label="Очистить поиск" onClick={()=>{set('');ref.current.focus()}}><X size={15}/></button>:shortcut&&<kbd>/</kbd>}</div>
}
function Empty({clear}){
 return <div className="sh-empty"><Search size={22}/>Разделы не найдены<button onClick={clear}>Сбросить поиск</button></div>
}
function Documentation({href}){
 return href?<a className="sh-doc" href={href} target="_blank" rel="noreferrer"><BookOpen size={15}/>Инструкция</a>:null
}
function SettingsPicker({groups,close,current}){
 const [term,set]=useState(''),root=useRef(null)
 const view=organize(groups,term)
 return <Dialog open onOpenChange={v=>{if(!v)close()}}><DialogContent className="sh-picker">
 <DialogTitle>Перейти в раздел</DialogTitle><DialogDescription className="sr-only">Доступные настройки панели</DialogDescription>
 <SearchBox term={term} set={set} root={root}/>
 <nav ref={root}>{view.map(g=><div key={g.label}><h3>{g.label}</h3>
 {g.items.map(({id,icon:Icon,label})=><Link key={id} data-setting to={url(id)} aria-current={current===id?'page':undefined} onClick={close}><Icon size={16}/>{label}<ChevronRight size={14}/></Link>)}</div>)}
 {!view.length&&<Empty clear={()=>set('')}/>}</nav>
 </DialogContent></Dialog>
}
export function SettingsTitle({groups,section,meta,scoped}){
 const [open,show]=useState(false)
 const {activeNode,activeNodeHa:ha}=useNode()
 const group=organize(groups,'').find(g=>g.items.some(x=>x.id===section))
 const scope=ha?( /^HA\b/i.test(ha.group_name)?ha.group_name:'HA · '+ha.group_name):activeNode?.name
 return <header className="sh-title">
 <div className="sh-crumb"><Link to="/settings"><ArrowLeft size={15}/>Все настройки</Link><ChevronRight size={13}/><button aria-haspopup="dialog" title="Перейти в другой раздел" onClick={()=>show(true)}>{group?.label||'Разделы'}<ChevronDown size={14}/></button></div>
 <div className="sh-top"><h1>{meta.title}</h1>{scoped&&scope&&<span className="sh-scope"><Layers size={14}/>{scope}{ha&&' · '+(ha.role==='primary'?'основной узел':'реплика')+' «'+activeNode?.name+'»'}</span>}<Documentation href={meta.docsHref}/></div>
 <p>{meta.description}</p>
 <details key={section}><summary><Info size={14}/>Как применяются изменения<ChevronDown size={14}/></summary><p>{meta.saveModeHint}</p>{meta.hint&&<p>{meta.hint}</p>}</details>
 {open&&<SettingsPicker groups={groups} current={section} close={()=>show(false)}/>}
 </header>
}
export function SettingsDesk({groups,docs,admin,term,set}){
 const {user}=useAuth()
 const key='relay:settings:pins:v1:'+user?.id
 const [pins,change]=useState(()=>{try{const data=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(data)?data:[]}catch{return []}})
 const [temporary,warn]=useState(false)
 const root=useRef(null)
 const view=organize(groups,term),all=groups.flatMap(g=>g.items)
 const pinned=pins.map(id=>all.find(x=>x.id===id)).filter(Boolean)
 function toggle(id){
  const next=pins.includes(id)?pins.filter(k=>k!==id):[...pins,id]
  change(next)
  try{localStorage.setItem(key,JSON.stringify(next));warn(false)}catch{warn(true)}
 }
 return <div className="sh-hub">
 <div className="sh-top"><h1>{admin?'Настройки':'Мой профиль'}</h1>
 {all.length>1&&<SearchBox term={term} set={set} root={root} shortcut/>}
 <Documentation href={docs}/></div>
 {!!pinned.length&&!term&&<div className="sh-pins"><Star size={15}/>{pinned.map(x=><Link key={x.id} to={url(x.id)}>{x.label}</Link>)}</div>}
 {temporary&&<small>Избранное доступно до перезагрузки страницы.</small>}
 <div className="sh-grid" ref={root}>
 {view.map(({label,Icon,items})=><section key={label}>
 <h2><Icon size={18}/>{label}</h2>
 {items.map(({id,label,description,icon:Item})=>{
 const saved=pins.includes(id)
 const action=(saved?'Убрать из избранного · ':'В избранное · ')+label
 return <div className="sh-row" key={id}>
 <Link data-setting={id} to={url(id)}><Item size={17}/><span><b>{label}</b><small>{hints[id]?.[0]||description}</small></span></Link>
 {all.length>1&&<button title={action} aria-label={action} aria-pressed={saved} onClick={()=>toggle(id)}><Star size={15}/></button>}</div>
 })}
 </section>)}
 {!view.length&&<Empty clear={()=>set('')}/>}
 </div></div>
}
