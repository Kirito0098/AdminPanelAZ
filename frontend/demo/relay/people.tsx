import {useAuth as useRelayAuth} from '@/context/AuthContext'
import {useFeatureModules as useRelayFeatures} from '@/context/FeatureModulesContext'
import {Link as RelayLink} from 'react-router-dom'
import {ArrowLeft,MoreHorizontal,Plus,Users,Ticket,Layers,CalendarClock,Download,BookOpen,Activity,PauseCircle,Clock3,CheckCircle2,SlidersHorizontal} from 'lucide-react'
import {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuItem,DropdownMenuSeparator} from '@/components/ui/dropdown-menu'
import {Button} from '@/components/ui/button'
import {useEffect,useRef} from 'react'

export function DirectoryHead({metrics,tab,count,enabled,onRequests,onPresets,onPause,onExport,onCreate,found,docs}){
 const {user:relayUser}=useRelayAuth(),{isEnabled:relayEnabled}=useRelayFeatures()
 const canDeliver=relayUser?.role==='admin'&&relayEnabled('qr_downloads')
 const guideUrl=docs.replace(/\/blob\/[^/]+\/docs\//,'/blob/design/relay-demo/docs/')
 const stats=[
  [Activity,metrics.active24h,'заходили за сутки','green'],
  [CheckCircle2,metrics.withPlan,'с планом',''],
  [Clock3,metrics.expiringOrExpired,'истекли или до 7 дней','amber'],
  [PauseCircle,metrics.suspended,'на паузе','']
 ]
 return <header className="ru-top">
 <div className="ru-heading"><h1>Абоненты</h1><span>{metrics.total}</span></div>
 <div className="ru-tools">
 {tab==='users'&&enabled&&<Button variant="outline" onClick={onRequests}><Ticket size={16}/>Заявки{count>0&&<b>{count}</b>}</Button>}
 {tab==='portal'&&canDeliver&&<Button asChild variant="outline"><RelayLink to="/settings/config_delivery?part=apps"><Layers size={16}/>Приложения</RelayLink></Button>}
 {tab!=='users' ? <Button asChild variant="outline" className="ru-docs"><a href={guideUrl} target="_blank" rel="noopener"><BookOpen size={16}/>Инструкция</a></Button> : <DropdownMenu><DropdownMenuTrigger asChild><Button variant="outline" aria-label="Меню абонентов"><MoreHorizontal size={18}/></Button></DropdownMenuTrigger>
 <DropdownMenuContent align="end">

 {enabled&&<DropdownMenuItem onSelect={onPresets}><Layers/>Шаблоны</DropdownMenuItem>}
 {enabled&&<DropdownMenuItem onSelect={onPause}><CalendarClock/>Пауза заявок</DropdownMenuItem>}
 <DropdownMenuItem onSelect={onExport}><Download/>Экспорт CSV ({found})</DropdownMenuItem>
 <DropdownMenuSeparator/>
 <DropdownMenuItem asChild><a href={guideUrl} target="_blank" rel="noopener"><BookOpen/>Инструкция</a></DropdownMenuItem>
 </DropdownMenuContent></DropdownMenu>}
 {tab==='users'&&<Button onClick={onCreate} disabled={!enabled} aria-label="Создать абонента"><Plus size={17}/>Создать<span> абонента</span></Button>}
 </div>
 {tab==='users'&&<div className="ru-stats">{stats.map(([Icon,value,label,tone])=>
 <span key={label} data-tone={tone}><Icon size={15}/><b>{value}</b> {label}</span>)}</div>}
 </header>
}
export function Avatar({user}){
 return <span aria-hidden className="ru-avatar" data-hue={user.id%5}>{user.username.slice(0,2).toUpperCase()}{user.online&&<i/>}</span>
}
export function FilterSwitch({active,onClick,filtered,total}){
 return <button type="button" className="ru-filter-btn" aria-expanded={active} onClick={onClick}><SlidersHorizontal size={15}/>Фильтры{filtered!==total&&<b>{filtered}</b>}</button>
}
export function Back({onBack}){
 const ref=useRef(null)
 useEffect(()=>{ref.current?.focus({preventScroll:true})},[])
 return <button ref={ref} className="ru-back" onClick={onBack}><ArrowLeft size={16}/>К списку абонентов</button>
}
// Keep the list mounted and restore both the page and the inner table scroll.
export function useDirectoryPosition(detailId){
 const last=useRef(null)
 useEffect(()=>{
  const main=document.querySelector('main')
  if(!main)return
  const table=main.querySelector('.ru-table')
  if(detailId){
   main.scrollTop=0
   window.scrollTo(0,0)
  }else if(last.current){
   const v=last.current
   requestAnimationFrame(()=>{
    main.scrollTop=v.main;window.scrollTo(0,v.window)
    if(table)table.scrollTop=v.table
    v.focus?.focus({preventScroll:true})
   })
  }
  if(detailId)return
  function save(){
   last.current={main:main.scrollTop,window:window.scrollY,table:main.querySelector('.ru-table')?.scrollTop||0,focus:document.activeElement}
  }
  main.addEventListener('click',save,true)
  return ()=>main.removeEventListener('click',save,true)
 },[detailId])
}
