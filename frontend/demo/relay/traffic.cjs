// Reuse period selection, view modes, row actions and detail dialogs from TrafficPage.
module.exports=function trafficView(source){
 function patch(pattern,jsx){
  const next=source.replace(pattern,()=>jsx)
  if(next===source)throw Error('Traffic reference changed: '+pattern)
  source=next
 }
 if(source.includes('export async function getTrafficClientSessions(')){
  patch('getTrafficClientSessions(client: string)',"getTrafficClientSessions(client: string, protocol = 'all')")
  patch('const params = new URLSearchParams({ client })','const params = new URLSearchParams({ client, protocol })')
  return source
 }
 if(source.includes('export default function TrafficClientDetails(')){
  patch('void getTrafficClientSessions(row.common_name)','let cancelled = false\n    setSessions(null)\n    void getTrafficClientSessions(row.common_name, row.protocol_type)')
  patch('.then(setSessions)', '.then(value=>{if(!cancelled)setSessions(value)})')
  patch('setSessions(null)\n        setSessionsError', 'if(cancelled)return\n        setSessions(null)\n        setSessionsError')
  patch('.finally(() => setSessionsLoading(false))\n  }, [row.common_name, sessionsReloadKey])', '.finally(() => {if(!cancelled)setSessionsLoading(false)})\n    return ()=>{cancelled=true}\n  }, [row.common_name, row.protocol_type, sessionsReloadKey])')
  patch('className="space-y-6"', 'className="flow-detail space-y-6"')
  patch('grid grid-cols-1 gap-3 pt-1 text-xs text-muted-foreground sm:grid-cols-2','flow-times')
  return source
 }
 const cells=`<TableCell className="flow-period-value">{formatBytes(r.traffic_period)}</TableCell>
    <TableCell className="flow-num">{formatBytes(r.period_sent)}</TableCell>
    <TableCell className="flow-num">{formatBytes(r.period_received)}</TableCell>
    <TableCell className="flow-num">{formatBytes(r.total_bytes)}</TableCell>
    <TableCell className="flow-share"><div title="Доля от общего трафика выборки"><ShareBar value={r.total_bytes} max={totalBytes}/></div>
    </TableCell>
    <TableCell><span className="flow-status" data-live={r.is_active}>{r.is_active?'Онлайн':'Офлайн'}</span></TableCell>
    <TableCell className="flow-time">{formatDateTime(r.last_seen_at)}
    </TableCell>`
 if(source.includes('function TrafficUsersView(')){
  patch(/<TableHead>Пользователь<\/TableHead>[\s\S]*?<TableHead>Статус<\/TableHead>/,`
    <TableHead>Абонент</TableHead><TableHead>Протокол</TableHead>
    <TableHead className="text-right">За период · {periodLabel}</TableHead>
    <TableHead className="text-right">{TRAFFIC_DOWN}</TableHead>
    <TableHead className="text-right">{TRAFFIC_UP}</TableHead>
    <TableHead className="text-right">За всё время</TableHead>
    <TableHead>Доля</TableHead><TableHead>Статус</TableHead><TableHead>Активность</TableHead>`)
  patch(/<\/RowToggle>\s*<div className="text-\[10px\] text-muted-foreground">[\s\S]*?<\/TableRow>/,`</RowToggle> <small title="Активные конфигурации" className="flow-count">{group.activeConfigsCount}/{group.configsCount}</small></TableCell>
   <TableCell className="flow-network">{group.protocols.map(p=><span key={p}>{protocolLabel(p)}</span>)}</TableCell>
   ${cells.replaceAll('r.traffic_period','group.trafficPeriod').replaceAll('r.total_bytes','group.totalBytes')
     .replaceAll('r.is_active','group.isActive').replaceAll('r.last_seen_at','group.lastSeenAt')
     .replace(/r\.(period_sent|period_received)/g,(_,k)=>'group.rows.reduce((n,x)=>n+x.'+k+',0)')}</TableRow>`)
  patch(/<\/RowToggle>\s*<\/TableCell>\s*<TableCell>\s*<ProtocolBadge protocol=\{row.protocol_type\}[\s\S]*?<\/TableRow>/,`</RowToggle>
   </TableCell><TableCell className="flow-network"><span>{protocolLabel(row.protocol_type)}</span></TableCell>
   ${cells.replace(/\br\./g,'row.')}</TableRow>`)

  patch('>Всего</p>', '>За период</p>')
  patch('{formatBytes(group.totalBytes)}</p>', '{formatBytes(group.trafficPeriod)}</p><small className="flow-proto">Всего {formatBytes(group.totalBytes)}</small>')
  return source+"\nimport {protocolLabel} from '@/lib/trafficFormat'"
 }
 source=source.replaceAll("'total_received'","'period_received'").replaceAll("'total_sent'","'period_sent'")
 // Never activate another node to follow a link. Resolve only after its rows are known.
 patch('const { activeNode, loading: nodeLoading } = useNode()', 'const { activeNode, nodes: availableNodes, loading: nodeLoading } = useNode()')
 patch(/const \[selectedClient, setSelectedClient\] = useState<string>\([\s\S]*?\n  \)/,`const [selectedClient, setSelectedClient] = useState('')
  const linkedClient=searchParams.get('client')
  const linkedNode=searchParams.get('node')
  const linkedProtocol=searchParams.get('protocol')
  const [followLink,setFollowLink]=useState(!!linkedClient)`)
 patch('stateNodeIdRef.current = activeNodeId',`stateNodeIdRef.current = activeNodeId
    setSelectedClient('')
    setSelectedProtocol('')`)
 patch(/if \(!selectedClient \|\| selectedProtocol\) return[\s\S]*?\}, \[selectedClient, selectedProtocol, data\?\.rows\]\)/,`if(!followLink||!linkedClient||!data||nodeLoading||data.node_id!==activeNodeId)return
    if(linkedNode&&linkedNode!==String(activeNodeId))return
    const matches=data.rows.filter(r=>r.common_name===linkedClient&&(!linkedProtocol||r.protocol_type===linkedProtocol))
    if(matches.length!==1)return
    setSelectedClient(linkedClient)
    setSelectedProtocol(matches[0].protocol_type)
    setFollowLink(false)
  }, [followLink,linkedClient,linkedNode,linkedProtocol,data,activeNodeId,nodeLoading])`)
 patch('const toggleClient = (name: string, protocol: string) => {',`const toggleClient = (name: string, protocol: string) => {
    setFollowLink(false)`)
 patch('const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {',`const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if(followLink && filteredRows.length!==1)return`)
 patch('const [search, setSearch] = useState(() => searchParams.get(\'client\') ?? \'\')',`const [search, setSearchValue] = useState(linkedClient??'')
  const setSearch=value=>{setSearchValue(value);setFollowLink(false)}
  const linkRows=followLink?(data?.rows??[]).filter(r=>r.common_name===linkedClient):[]`)
 patch('total_received: TRAFFIC_UP','period_received: TRAFFIC_UP')
 patch('total_sent: TRAFFIC_DOWN','period_sent: TRAFFIC_DOWN')
 patch("useState<SortKey>('total_bytes')","useState<SortKey>('traffic_period')")
 patch("label: 'Пользователи', icon: Users","label: 'Абоненты', icon: Users")
 const period=source.match(/<TrafficPeriodControls\s+retentionDays=\{retentionDays\}\s+mode=\{overviewMode\}[\s\S]*?\/>/)[0]
 const grouping=source.match(/<ViewModeToggle\s+value=\{viewMode\}[\s\S]*?\/>/)[0]
 patch(period,'')
 patch(grouping,'')
 patch(/const totalBytes = useMemo\([\s\S]*?\n  \)/,`const totalBytes=sumRows('total_bytes')||1
  const down=sumRows('period_sent'),up=sumRows('period_received')
  const volume=down+up
  const direction=volume?Math.round(down*100/volume):0`)
 patch(/<div className="space-y-4">\s*<ConfirmDialogHost dialogProps=\{dialogProps\} \/>\s*<div className="flex flex-wrap items-center justify-end gap-2">/,`<div className="flow space-y-4">
   <ConfirmDialogHost dialogProps={dialogProps}/>
   <div className="flow-tools"><div className="flow-period">${period}</div>`)
 patch(/<div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">[\s\S]*?<Card ref=\{clientsCardRef\}[\s\S]*?<div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:justify-end">/,`
  <section className="flow-stats" aria-label="Сводка трафика">
    <article>
      <div className="flow-volume"><span>Трафик · {periodColumnSubtitle}</span><strong>{formatBytes(volume)}</strong></div>
      <div className="flow-meter" aria-hidden>{volume>0 && <><i style={{width:direction+'%'}}/><i style={{width:(100-direction)+'%'}}/></>}</div>
      <div className="flow-pair">
       <div><span><ArrowDownToLine size={14}/>{TRAFFIC_DOWN}</span><b>{formatBytes(down)}</b></div>
       <div><span><ArrowUpFromLine size={14}/>{TRAFFIC_UP}</span><b>{formatBytes(up)}</b></div>
      </div>
    </article>
    <article>
      <span><Users size={15}/>{viewMode==='users'?'Абоненты':'Клиенты'}</span>
      <strong>{viewMode==='users'?userGroups.length:distinctClientsCount}</strong>
      <small className="flow-online"><i className="flow-live" data-live={configsActiveCount>0}/>{viewMode==='users'?userGroups.filter(g=>g.isActive).length:new Set(filteredRows.filter(r=>r.is_active).map(r=>r.common_name)).size} онлайн</small>
    </article>
    <article>
      <span><TrendingUp size={15}/>Лидер</span>
      <strong>{formatBytes(topPeriod)}</strong>
      <small title={topName??''}>{topName||'Нет данных'}</small>
    </article>
  </section>
  <Card ref={clientsCardRef} className="flow-table scroll-mt-20">
   <CardHeader className="flow-head">
    {followLink&&data&&<div role="status" className="text-sm">
     {linkedNode&&linkedNode!==String(activeNodeId)
      ? 'Узел в ссылке · '+(availableNodes.find(n=>String(n.id)===linkedNode)?.name||'не найден')+'. Сейчас показан '+activeNode?.name+'. Карточка не открыта.'
      : linkRows.length>1&&!linkedProtocol
       ? <>Выберите протокол для {linkedClient} · {activeNode?.name}
         <div className="flex flex-wrap gap-2 mt-2">{linkRows.map(row=>
          <button type="button" className="rounded-md border px-3 py-2" key={row.protocol_type} onClick={()=>toggleClient(row.common_name,row.protocol_type)}>{protocolLabel(row.protocol_type)}</button>)}</div></>
       : 'Конфигурация из ссылки не найдена на этом узле.'}
    </div>}
    <div className="flow-title"><CardTitle>Расход трафика <small title="Число строк в выборке">{viewMode==='users'?userGroups.length:filteredRows.length}</small></CardTitle>
      ${grouping}
    </div>
    {summary?.latest_sample_at && <CardDescription>Последний снимок · {formatDateTime(summary.latest_sample_at)}</CardDescription>}
    <div className="flow-filter">`)
 patch('className="relative sm:w-56"', 'className="flow-search relative"')
 patch(/placeholder=\{\s*viewMode === 'users'[\s\S]*?\}\s*className="h-9 pl-9 text-xs"/,'placeholder="Поиск по клиенту или абоненту" aria-label="Поиск по клиенту или абоненту" className="h-9 pl-9 text-xs" ')
 patch(/(<Input\s+value=\{search\}[\s\S]*?\/>)/,source.match(/<Input\s+value=\{search\}[\s\S]*?\/>/)[0]+'{search && <button className="flow-clear" aria-label="Очистить поиск" onClick={()=>setSearch("")}>×</button>}')
 patch(/<TableHead>Клиент<\/TableHead>\s*<TableHead>Протокол<\/TableHead>[\s\S]*?<TableHead>Статус<\/TableHead>/,`
    <TableHead>Клиент</TableHead><TableHead>Протокол</TableHead>
    <TableHead className="text-right">За период · {periodColumnSubtitle}</TableHead>
    <TableHead className="text-right">{TRAFFIC_DOWN}</TableHead>
    <TableHead className="text-right">{TRAFFIC_UP}</TableHead>
    <TableHead className="text-right">За всё время</TableHead>
    <TableHead>Доля</TableHead><TableHead>Статус</TableHead><TableHead>Активность</TableHead>`)
 patch(/<\/RowToggle>\s*<\/TableCell>\s*<TableCell>\s*<ProtocolBadge protocol=\{r.protocol_type\}[\s\S]*?<\/TableRow>/,`</RowToggle>
      </TableCell><TableCell className="flow-network"><span>{protocolLabel(r.protocol_type)}</span>
    </TableCell>
    ${cells}</TableRow>`)

 patch('w-full p-4 text-left transition-colors hover:bg-muted/40','flow-mobile w-full p-4 text-left transition-colors hover:bg-muted/40')
 patch(/<div className="mt-3 grid grid-cols-2 gap-3 text-xs">[\s\S]*?<ShareBar value=\{row.total_bytes\}/,`<div className="flow-mobile-data">
   <span>За период · {periodLabel}<b>{formatBytes(row.traffic_period)}</b></span>
   <span>За всё время<b>{formatBytes(row.total_bytes)}</b></span>
   <span>{TRAFFIC_DOWN}<b>{formatBytes(row.period_sent)}</b></span>
   <span>{TRAFFIC_UP}<b>{formatBytes(row.period_received)}</b></span>
  </div><div className="mt-3"><ShareBar value={row.total_bytes}`)
 return source
}
