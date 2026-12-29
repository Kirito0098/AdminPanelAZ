// Keep panel handlers and permission guards. Adapt only the demo presentation.
module.exports=function(source){
 function patch(pattern,jsx){
  const next=source.replace(pattern,()=>jsx)
  if(next===source)throw Error('Monitoring reference changed: '+pattern)
  source=next
 }
 if(source.includes('function TrafficUsersView(')||source.includes('export default function TrafficClientDetails('))return require('./traffic.cjs')(source)
 if(source.includes('export default function TrafficPeriodControls(')){
  patch('const rangeLabel =', `const dateLabel=value=>value.split('-').reverse().join('.').slice(0,5)
  const rangeLabel =`)
  patch('${customFrom} — ${customTo}','${dateLabel(customFrom)} — ${dateLabel(customTo)}')
  patch('fixed z-[80] rounded-md border bg-background p-2 shadow-lg','relay-period fixed z-[80] rounded-md border bg-background p-2 shadow-lg')
  return source
 }
 if(source.includes('export default function MonitoringConnectionsList(')){
  patch('w-full min-w-[1080px] table-fixed','watch-rows w-full min-w-[1080px] table-fixed')
  // The same client name can exist on more than one node.
  source="import {Diagnosis} from 'relay-care'\n"+source
  source=source.replace(/<Link\s+to=\{\x60\/monitoring\?tab=traffic[^\n]+([\s\S]*?)<\/Link>/g,
    (_,body)=>'<span className="care-name"><TrafficLink row={row}'+body+'</TrafficLink><Diagnosis row={row} fleet={showNodeColumn} compact/></span>')
  source+=`
   import {useNode as useRelayNode} from '@/context/NodeContext'
   import {useNavigate as useTrafficNavigation} from 'react-router-dom'
   function TrafficLink({row,children,...props}){
    const {activate,activeNode,nodes}=useRelayNode()
    const navigate=useTrafficNavigation()
    const target=nodes.find(n=>n.name===row.nodeName)
    const to='/monitoring?tab=traffic&client='+encodeURIComponent(row.clientName)+'&protocol='+row.protocol
    return <Link {...props} title={'Трафик · '+row.nodeName+' · '+row.clientName} to={to} onClick={async e=>{
     if(!target||target.id===activeNode?.id||e.ctrlKey||e.metaKey||e.shiftKey)return
     e.preventDefault()
     await activate(target.id)
     navigate(to)
    }}>{children}</Link>
   }`
  patch('w-[124px]', 'w-[121px]')
  patch('label={NOC_SORT_LABELS.time}', 'label="Активность"')
  patch(/\{showNodeColumn && <TableHead[^>]+>Узел<\/TableHead>\}/,'')
  patch(/\{showNodeColumn && \(\s*<TableCell className="text-sm">\s*<NodeCell row=\{row\} \/>\s*<\/TableCell>\s*\)\}/,'')
  patch(/<div className="flex flex-wrap items-center gap-1.5">\s*\{row.interfaceName && \(\s*<span className="font-mono/,`<div className="flex flex-wrap items-center gap-1.5">
                        {showNodeColumn && <NodeCell row={row}/>}
                        {row.interfaceName && (
                          <span className="font-mono`)
  patch('w-[140px]">Адрес / локация','w-[169px]">Адрес / локация')
  patch('w-[90px]">{COL_VPN_IP}', 'w-[111px]">{COL_VPN_IP}')
  patch('w-[86px] text-xs','w-[110px] text-xs')
  patch('w-[140px] xl:w-[200px]','w-[145px] xl:w-[165px]')
  return source
 }
 if(source.includes('export default function ServiceMatrix(')){
  source="import {ServiceLog} from 'relay-care'\n"+source
  patch('{allowRestart && onRestart && (','{!s.active && <ServiceLog service={s}/>} {allowRestart && onRestart && (')
  patch('grid gap-3 sm:grid-cols-2 lg:grid-cols-3','watch-matrix')
  patch('className="md:hidden">Перезапустить','className="watch-restart">Перезапустить')
  return source
 }
 if(source.includes('export default function PanelResourceHistoryCharts(')){
  const alert=source.match(/<SettingsAlert variant="info" title="Что измеряется">[\s\S]*?<\/SettingsAlert>/)[0]
  patch(alert,`<details className="watch-source"><summary>Что входит в ресурсы панели</summary>${alert}</details>`)
  return source
 }
 if(source.includes('function LogsPage(')){
  patch('notifyError(message)','if(manual)notifyError(message)')
  patch("const [actionSearch, setActionSearch] = useState('')","const [actionSearch,setActionSearch]=useState(()=>new URLSearchParams(location.hash.split('?')[1]).get('signal')||'')")
  patch("const [search, setSearch] = useState('')","const [search,setSearch]=useState(()=>new URLSearchParams(location.hash.split('?')[1]).get('event')||'')")
  patch('<TabsList className="flex h-auto w-full flex-wrap justify-start gap-1">','<TabsList className="watch-log-nav" aria-label="Виды журналов">')
  patch('OpenVPN события','События')
  patch('OpenVPN сокеты','Сокеты')
  patch('max-h-[28rem] overflow-auto','watch-log max-h-[28rem] overflow-auto')
  patch('className="space-y-3">\n      <div className="flex', 'className="watch-viewer space-y-3">\n      <div className="flex')
  patch('Хвост логов из Unix-сокетов OpenVPN на активном узле','Последние события активного узла')
  patch('События management interface','События OpenVPN')
  return source
 }
 if(source.includes('function TrafficPage(')||source.includes('function ServerMonitorPage(')){
  if(source.includes('function TrafficPage(')){
   patch("useState<OverviewPreset>('30d')","useState<OverviewPreset>(searchParams.get('period')==='1d'?'1d':'30d')")
   patch("useState<TrafficPeriodPreset>('30d')","useState<TrafficPeriodPreset>(searchParams.get('period')==='1d'?'1d':'30d')")
   patch("const [selectedProtocol, setSelectedProtocol] = useState<string>('')","const [selectedProtocol,setSelectedProtocol]=useState(()=>searchParams.get('protocol')||'')")
   patch('const filteredRows = useMemo',`const [vpn,setVpn]=useState(()=>searchParams.get('protocol')||'')
  const filteredRows = useMemo`)
   patch('const rows = [...(data?.rows ?? [])]',"const rows = (data?.rows ?? []).filter(r=>!vpn||r.protocol_type===vpn)")
   patch('[data?.rows, search, sortKey]', '[data?.rows, search, sortKey, vpn]')
   patch('[search, sortKey, viewMode]', '[search, sortKey, viewMode,vpn]')
   patch(/const configsActiveCount =[\s\S]*?const configsCount = data\?\.rows.length \?\? 0/,`const configsActiveCount=countActiveRows(filteredRows)
  const distinctClientsCount=countDistinctClients(filteredRows)
  const configsCount=filteredRows.length
  function sumRows(key){return filteredRows.reduce((n,r)=>n+(r[key]??0),0)}`)
   source=source.replace(/summary\?\.(period_sent|period_received|total_received|total_sent) \?\? 0/g,(_,key)=>"sumRows('"+key+"')")
   patch(/<div className="relative sm:w-56">\s*<Search/,`<select className="watch-protocol" aria-label="Протокол трафика" value={vpn} onChange={e=>setVpn(e.target.value)}>
     <option value="">Все протоколы</option>
     {Array.from(new Set(data.rows.map(row=>row.protocol_type))).map(id=><option key={id} value={id}>{protocolLabel(id)}</option>)}
    </select>
    <div className="relative sm:w-56"><Search`)
   source=require('./traffic.cjs')(source)
  }
  const alert=source.match(/<SettingsAlert variant="info" title="Данные активного узла">[\s\S]*?<\/SettingsAlert>/)[0]
  patch(alert,`<details className="watch-source"><summary>Источник · {activeNode?.name ?? 'Активный узел'}</summary>${alert}</details>`)
  return source
 }
 if(source.includes('const connectionsBar =')){
  patch('grid min-w-0 gap-4 lg:grid-cols-2','watch-charts')
  patch(/<MonitoringChartCard title="Активные подключения"[\s\S]*?<\/MonitoringChartCard>/,`<MonitoringChartCard title="По протоколам" description="Доля активных подключений" icon={BarChart3}>
    <ProtocolRing rows={connectionsBar}/>
  </MonitoringChartCard>`)
  patch('Серверная история · ${historyPeriod}',"История · ${historyPeriod.replace('h',' ч')}")
  patch('Подключения во времени','Динамика подключений')
  return source+`
 function ProtocolRing({rows}){
  const total=rows.reduce((n,r)=>n+r.count,0)
  let offset=0
  return <div className="watch-ring">
   <div><svg aria-hidden viewBox="0 0 120 120">
    <circle cx="60" cy="60" r="52" stroke="hsl(var(--muted))"/>
    {rows.map(r=>{
     const share=total?100*r.count/total:0,start=offset
     offset+=share
     return <circle key={r.id} cx="60" cy="60" r="52" pathLength="100" stroke={getProtocolBarColor(r.id)}
       strokeDasharray={Math.max(share-Math.min(.8,share*.1),0)+' 100'} strokeDashoffset={-start}/>
    })}
   </svg><strong>{total}</strong><small>онлайн</small></div>
   <ul>{rows.map(r=><li key={r.id}><i style={{background:getProtocolBarColor(r.id)}}/>{r.name}
    <b>{r.count}</b><span>{total?Math.round(100*r.count/total):0}%</span></li>)}</ul>
  </div>
 }`
 }
 patch(/<div className="space-y-6">\s*<ConfirmDialogHost/,'<div className="watch" data-view={tab}><ConfirmDialogHost')
 patch('nocActive && isFederated\n                ?', "tab==='resources' && resourceScope==='panel' ? 'Панель' : nocActive && isFederated\n                ?")
 // Controls belong to the selected panel, so switching tabs never moves navigation.
 patch('export default function MonitoringPage() {',`export default function MonitoringPage(){
   const [mode,setMode]=useState(window.watchMode)
   useEffect(()=>{
    const update=()=>setMode(window.watchMode)
    window.addEventListener('relay-watch-mode',update)
    return ()=>window.removeEventListener('relay-watch-mode',update)
   },[])
   return <WatchPage key={mode} mode={mode}/>
 }
 function WatchPage({mode}){`)
 source="import {Problems} from 'relay-care'\n"+source
 patch('<NocIncidentFeed items={incidents} failed={incidentsFailed} />','')
 patch('<TrafficPage />','<TrafficPage key={new URLSearchParams(location.hash.split("?")[1]).get("client")} />')
 patch('<LogsPage />','<LogsPage key={location.hash} />')
 patch('streamErrorRef.current = message\n            notifyError(message)','streamErrorRef.current = message')
 patch("if (nodes.length > 1) setScope('all')","if (nodes.length > 1 && !(careLocation.state?.origin && tab==='services')) setScope('all')")
 patch("if (scopeInitialized) storage.write('scope', scope)", "if (scopeInitialized && !careLocation.state?.origin) storage.write('scope', scope)")
 source="import {useLocation as useCareLocation} from 'react-router-dom'\n"+source
 patch("function WatchPage({mode}){","function WatchPage({mode}){const careLocation=useCareLocation();")
 patch('<Tabs value={tab}', '<Problems mode={mode} tab={tab} scope={scope} setScope={setScope}/><Tabs value={tab}')
 patch('status={nocActive && isFederated ? fleetStatus : activeNode?.status}',"status={nocActive && isFederated ? fleetStatus : mode==='fault'&&activeNode?.id===3?'offline':activeNode?.status}")
 patch('const nodeOffline = activeNode?.status', "const nodeOffline = (mode==='fault'&&activeNode?.id===3)||activeNode?.status")
 patch('Работают ${activeServices} из ${totalServices} служб', "${totalServices?'Работают '+activeServices+' из '+totalServices+' служб':'Статус служб неизвестен'}")
 patch('title="Нет данных о службах"', 'title={nodeOffline?"Агент не отвечает":"Нет данных о службах"}')
 patch('description="Список служб появится после успешного опроса узла"', 'description={nodeOffline?"Проверьте доступность узла и состояние агента. Управление службами недоступно до восстановления связи.":"Список служб появится после успешного опроса узла"}')
 patch('<HaReplicaBanner />',`<HaReplicaBanner />
   {mode!=='normal' && <div className="watch-state" role="status">
    Демо · {{empty:'Нет данных',fault:'Частичный отказ',stress:'Высокая нагрузка',signals:'Аномалии клиентов'}[mode]}
    <button onClick={()=>{window.watchMode='normal';document.querySelector('.watch-demo select').value='normal';window.dispatchEvent(new Event('relay-watch-mode'))}}>Вернуть штатный режим</button>
   </div>}`)
 patch(/<Card>\s*<CardHeader className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">/, '<Card className="watch-clients"><CardHeader className="watch-client-head">')
 patch("label: 'Пользователи', icon: Users","label: 'Абоненты', icon: Users")
 patch(/<NocConnectionFilters\s+className="w-full"/,`<details className="watch-more" open={!!(filterNode||filterCity||filterIsp||minDuration!=='any')}>
  <summary>Фильтры и сортировка</summary>
  <NocConnectionFilters className="watch-filters"`)
 patch(/onSortDirChange=\{setSortDir\}\s*\/>/,`onSortDirChange={setSortDir}/></details>
  {(search||filterNode||filterCity||filterIsp||minDuration!=='any'||protocolFilter!=='all') &&
   <button className="watch-clear" onClick={()=>{setSearch('');setProtocolFilter('all');setFilterCity('');setFilterNode('');setFilterIsp('');setMinDuration('any')}}>Сбросить фильтры ×</button>}`)
 const info=source.match(/<SettingsAlert variant="info" title="Ресурсы VPN-узла, не панели">[\s\S]*?<\/SettingsAlert>/)[0]
 patch(info,`<details className="watch-source"><summary>Источник · {activeNode?.name} · VPN-узел</summary>${info}</details>`)
 const controls=source.match(/actions=\{\s*nocActive \? \(\s*<>([\s\S]*?)<\/>\s*\) : undefined/)[1]
 patch(/description=\{\s*nocActive \? \([\s\S]*?actions=\{\s*nocActive[\s\S]*?\) : undefined\s*\}/,'description={undefined}')
 patch('<TabsContent value={tab} className="flex flex-col gap-4">',`<TabsContent value={tab} className="flex flex-col gap-4">
    <div className="watch-controls">${controls}</div>`)
 patch('<TabsList className="flex h-auto w-full flex-wrap justify-start gap-1">','<TabsList className="watch-nav" aria-label="Разделы наблюдения">')
 patch(/<Icon size=\{14\} \/>\s*\{meta.label\}[\s\S]*?<\/TabsTrigger>/,`<Icon size={17} aria-hidden/>
  {id==='connections'?<><span className="watch-long">Подключения</span><span className="watch-short">Онлайн</span></>:meta.label}
  </TabsTrigger>`)
 patch('inline-flex h-9 items-center rounded-lg border bg-muted/40 p-0.5','watch-segments')
 const details=source.match(/<SettingsAlert variant="info" title=\{isFederated[\s\S]*?<\/SettingsAlert>/)[0]
 patch(details,'')
 patch(/<div className="flex flex-wrap items-center gap-2">\s*\{data\?\.server_ip[\s\S]*?\{isFederated && \(\s*<div className="ml-auto flex items-center gap-2">/,`<div className="watch-line">
    <details><summary>Источник данных</summary>
      <div>${details}
       <NocDataFreshness timestamp={data.timestamp} refreshIntervalSec={REFRESH_INTERVAL} geoipMode={data.geoip_mode}
         dataSource={data.openvpn_data_source} globalStats={data.openvpn_global_stats} servedFromCache={data.served_from_cache}/>
      </div>
    </details>
    <span>Снимок · {formatDateTime(data.timestamp)}</span>
    {tab==='services' && totalServices>0 && <span>Работают {activeServices} из {totalServices}</span>}
    {data.server_ip && <span>{data.server_ip}</span>}
    {isFederated && tab==='connections' && (
       <div className="ml-auto flex items-center gap-2">`)
 patch(/<Card>\s*<CardHeader className="pb-3">\s*<CardTitle className="flex items-center gap-2 text-base">\s*<Server size=\{18\} \/>\s*Сводка по узлам[\s\S]*?<CardContent className="pt-0">/,`<details className="watch-nodes"><summary>Узлы и сравнение
  <span>{data.nodes_online} из {data.nodes_total} онлайн</span></summary><div>`)
 patch(/<\/CardContent>\s*<\/Card>\s*\)\}\s*<div className=\{cn\('grid gap-4 sm:grid-cols-2', awg2Enabled[^>]+>/,`</div></details>)}
    <div className="watch-kpis">`)
 patch('className="transition-colors hover:border-primary/30"','className="watch-kpi"')
 patch(/<div className="overflow-x-auto rounded-md border">\s*<Table>\s*<TableHeader>\s*<TableRow>\s*<TableHead>Узел<\/TableHead>[\s\S]*?<\/Table>\s*<\/div>/,`<div className="watch-services">{sortedNodeSummary.map(n=>
   <button key={n.node_id} onClick={()=>goToNode(n.node_id,n.node_name)}>
    <strong>{n.node_name} ↗</strong><small>{n.server_ip}</small>
    <div><NodeStatusBadge status={n.status}/> {n.error||n.active_services+" из "+n.total_services+" работают"}</div>
    {data.services.filter(s=>s.description===n.node_name).map(s=><p key={s.name}>{s.name}<span data-ok={s.active}>{s.active?'Работает':'Остановлена'}</span></p>)}
   </button>)}</div>`)
 patch('Для детальной матрицы переключитесь на режим «Активный узел»','Выберите узел для подробной проверки')
 return source
}
