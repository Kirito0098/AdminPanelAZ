import {DeviceIcon,deviceName} from './device'
import {Children, isValidElement, type ReactNode} from 'react'
import {Tabs,TabsList,TabsTrigger,TabsContent} from '@/components/ui/tabs'
import {Cable, ChevronRight, CalendarDays, Gauge, CircleMinus} from 'lucide-react'
import {DialogTitle,DialogDescription} from '@/components/ui/dialog'

export function ActionHeader({config,protocol,status,node,missing}) {
  return <div className="ra-head">
    <span className="ra-symbol"><DeviceIcon config={config} size={24}/></span>
    <div>
      <div className="ra-title">
        <DialogTitle title={config.client_name}>{config.client_name}</DialogTitle>
        <span data-tone={status.variant}>{status.label}</span>
      </div>
      <DialogDescription>{[deviceName(config),protocol,node||config.node_name,config.owner_username && '@'+config.owner_username].filter(Boolean).join('  ·  ')}</DialogDescription>
      {missing && <small>Политика не загружена</small>}
    </div>
  </div>
}

export function Command({action,busyAction,destructive}) {
  return <button type="button" className="ra-command" data-key={action.key}
    disabled={busyAction!==null} title={action.title??action.label} onClick={action.onClick}>
    {busyAction===action.key?<span className="ra-busy"/>:action.key==='clear-traffic-limit'?<CircleMinus/>:action.icon}
    <span>{action.label}</span>
    {!destructive && <ChevronRight className="ra-arrow"/>}
  </button>
}

function Usage({policy,until}) {
  const limit=policy?.traffic_limit_bytes
  const used=policy?.traffic_consumed_bytes??0
  const percent=limit?Math.min(100,Math.max(0,100*used/limit)):0
  return <div className="ra-usage">
    <div><small><CalendarDays/>Доступ до</small><strong>{until}</strong></div>
    <div><small><Gauge/>Трафик</small>
      <strong>{policy?.traffic_consumed_human??'—'} <span>{limit?'/ '+policy.traffic_limit_human:policy?'без лимита':''}</span></strong>
      {limit>0 && <div className="ra-meter"><i style={{width:percent+'%'}}/></div>}
    </div>
  </div>
}

const groups=[
  ['Действия','Управление','Опасная зона'],
  ['Доступ','Доступ до','Ключ продления'],
  ['Профиль','Основное','Теги'],
  ['Файлы','Файлы профиля','Клиентский портал']
]
export function ActionPages({children,policy,until,profileFirst}:{profileFirst?:boolean,children:ReactNode,policy:any,until:string}){
  const sections=Children.toArray(children).filter(isValidElement<{title?:string}>)
  const panels=groups.map(([name,...titles])=>({
    name,items:titles.flatMap(title=>sections.filter(s=>s.props.title===title))
  })).filter(p=>p.items.length)
  const other=sections.filter(s=>s.props.title&&!groups.some(g=>g.slice(1).includes(s.props.title??'')))
  if(other.length)panels.push({name:'Ещё',items:other})
  if(!panels.length)return <div className="ra-empty">{children}</div>
  return <Tabs defaultValue={profileFirst&&panels.some(p=>p.name==='Профиль')?'Профиль':panels[0].name} className="ra-tabs">
    <TabsList aria-label="Управление клиентом">{panels.map(({name})=>
      <TabsTrigger key={name} value={name}>{name}</TabsTrigger>)}</TabsList>
    {panels.map(({name,items})=><TabsContent key={name} value={name}>
      {name==='Действия'&&<Usage policy={policy} until={until}/>}
      {items.map(item=><div key={item.props.title} data-part={item.props.title}>{item}</div>)}
    </TabsContent>)}
  </Tabs>
}

