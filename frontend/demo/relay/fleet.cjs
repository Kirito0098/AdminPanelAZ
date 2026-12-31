module.exports=function adapt(s){
 function patch(a,b){
  const next=s.replace(a,()=>b)
  if(next===s)throw Error('Nodes reference changed: '+a)
  s=next
 }
 const actions=s.match(/<NodeActions\s+node=\{node\}[\s\S]*?\/>/)[0].replace(/\s+compact\s+\/>/,' />')
 const proxy=s.match(/<ProxyNodePanel\s+node=\{node\}[\s\S]*?\/>/)[0]
 s="import ProxyRemotes from '../../demo/relay/ProxyRemotes'\nimport {connectFleet,FleetNav,FleetTable,FleetTools,useFleet,impact} from '../../demo/relay/Fleet'\n"+s
 patch('    nodes,\n    syncGroups,','    nodes:rawNodes,\n    syncGroups,')
 patch('  const { features, isEnabled } = useFeatureModules()',`  const ui=useFleet()
  useEffect(()=>{
   window.addEventListener('relay-watch-mode',refreshSyncGroups)
   return ()=>window.removeEventListener('relay-watch-mode',refreshSyncGroups)
  },[refreshSyncGroups])
  const openServices=async n=>{try{
    ui.remember()
    const top=document.querySelector('main')?.scrollTop||0
    if(n.id!==activeNode?.id)await activate(n.id)
    navigate('/monitoring?tab=services',{state:{origin:'/nodes',target:n.id,node:activeNode?.id,mode:window.watchMode,top,y:window.scrollY}})
   }catch{notifyError('Не удалось выбрать узел') }}
  const [preview,setPreview]=useState(false)
  const [fromGroup,setFromGroup]=useState(false)
  const { features, isEnabled } = useFeatureModules()
  const nodes=connectFleet(rawNodes.filter(n=>features.proxy_nodes||n.node_kind!=="proxy").map(n=>{
   const stats=window.fleet.stats(n)
   return {...n,ha:window.fleet.ha(n),metadata:{...n.metadata,agent_version:n.agent_version},stats,client_count:stats.count,status:stats.offline?'offline':stats.unknown?'unknown':n.status}
  }))`)
 patch('title="Узлы"','title="Инфраструктура"')
 patch('Добавить узел','{ui.view==="proxy"?"Добавить прокси":"Добавить узел"}')
 patch('  const onlineCount = nodes.filter',`  const scoped=nodes.filter(n=>n.stats.proxy===(ui.view==='proxy'))
  useEffect(()=>{setSelectedNodeIds([])},[ui.view])
  const onlineCount = scoped.filter`)
 patch('const offlineCount = nodes.filter','const offlineCount = scoped.filter')
 patch('const unknownCount = nodes.filter','const unknownCount = scoped.filter')
 patch("label: 'Все', count: nodes.length","label: 'Все', count: scoped.length")
 patch("const [statusFilter, setStatusFilter] = useState<'all' | NodeStatus>('all')","const {statusFilter,setStatusFilter}=ui")
 patch("statusFilter === 'all' ? nodes : nodes.filter((n) => n.status === statusFilter)","ui.filter(statusFilter === 'all' ? scoped : scoped.filter(n=>n.status===statusFilter))")
 patch('<div className="space-y-6">\n      <PageSectionHeader','<div className="fl-page">\n      <PageSectionHeader')
 patch(/titleAddon=\{<NodeBadge[\s\S]*?docsHref=/,'docsHref=')
 patch(/\{nodes.length > 0 && \(\s*<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4"[\s\S]*?\{showMtlsStatus/,`<FleetNav ui={{...ui,openServices}} groups={syncGroups} enabled={proxyNodesEnabled} nodes={nodes} active={activeNode}/>
      <div className="fl-settings" hidden={ui.view!=='settings'}>
      {showMtlsStatus`)
 patch('<NodeSyncGroupSection',`</div><div className="fl-settings" hidden={ui.view!=='ha'}><NodeSyncGroupSection`)
 patch('{rollPolling && (','</div>{rollPolling && (')
 patch('<Card className="overflow-hidden border-border/70">','<Card className="fl-list" hidden={ui.view!=="nodes"&&ui.view!=="proxy"}>')
 patch(/<CardHeader className="border-b border-border\/60 bg-muted\/15 pb-4">[\s\S]*?\{nodes.length > 0 && \(/,`<CardHeader className="fl-head"><div className="fl-bar">
  <FleetTools ui={ui}/>
  {nodes.length > 0 && (`)
 patch("label: '?', count: unknownCount","label: 'Нет данных', count: unknownCount")
 patch("onClick={() => setStatusFilter('all')}","onClick={()=>{ui.search('');setStatusFilter('all')}}")
 patch('<CardContent className="pt-4">','<CardContent className="fl-body">')
 patch('<NodeBulkActionsBar','{visibleSelectedIds.length>0&&<div className="fl-bulk"><NodeBulkActionsBar')
 patch(/<ResponsiveDataView\s+breakpoint="wide"[\s\S]*?desktopClassName="overflow-x-auto"\s*\/>/,`</div>}
  <FleetTable all={nodes} ui={ui} nodes={filteredNodes} active={activeNode?.id} selected={visibleSelectedIds}
   toggle={toggleNodeSelection} selectAll={clear=>setSelectedNodeIds(clear?[]:filteredNodes.map(n=>n.id))}
   monitor={openServices}
   actions={node=>{
    const isActive=activeNode?.id===node.id,isProxy=isProxyNode(node)
    return <>${actions}{proxyNodesEnabled&&isProxy&&(${proxy})}</>
   }}/>
  `)
 patch('{nodes.length === 0 ? (','{scoped.length === 0 ? (')
 patch('title="Нет узлов"','title={ui.view==="proxy"?"Нет прокси":"Нет VPN-узлов"}')
 patch('description="Добавьте первый VPN-сервер с установленным node agent для управления через панель"','description={ui.view==="proxy"?"Добавьте прокси и укажите адрес назначения.":"Добавьте первый VPN-сервер."}')
 patch('Добавить первый узел','{ui.view==="proxy"?"Добавить прокси":"Добавить первый узел"}')
 patch('</Card>','</Card>{ui.view==="proxy"&&proxyNodesEnabled&&<div className="fl-box"><ProxyRemotes nodes={nodes} expanded={ui.expanded} active={activeNode?.id}/></div>}')
 patch('Узел: <strong>{confirmTarget.name}</strong>','Узел: <strong>{confirmTarget.name}</strong> · {impact([confirmTarget])}')
 patch("{confirmAction === 'delete' ? `, клиентов: ${confirmTarget.client_count ?? 0}` : null}",'')
 patch("description={\n          bulkConfirmAction === 'delete'",`description={<>{impact(bulkConfirmAction==='delete'?bulkDeleteTargets:bulkConfirmAction==='update-agents'?rollingUpdateCandidates(getSelectedNodes(filteredNodes,visibleSelectedIds)):mtlsSwitchCandidates(getSelectedNodes(filteredNodes,visibleSelectedIds)))} {' '}
          {bulkConfirmAction === 'delete'`)
 patch(') : undefined\n        }\n        alert={\n          bulkConfirmAction',') : undefined}</>\n        }\n        alert={\n          bulkConfirmAction')
 patch("const openCreate = () => {","const openCreate = () => {setPreview(false);")
 patch('resetDialogForm()\n    setShowDialog(true)',"resetDialogForm();if(ui.view==='proxy')handleNodeKindChange('proxy');setShowDialog(true)")
 patch('API-ключ оставьте пустым, если не меняете.', 'Чтобы сохранить действующий ключ, оставьте поле пустым.')
 patch('    setEditing(node)', '    setPreview(false);setEditing(node)')
 patch('    setSubmitting(true)',`    if(!preview){
     if(!editing?.is_local&&!Number.isInteger(port)){notifyError('Порт должен быть целым числом');return}
     if(!editing?.is_local&&(!trimmedHost||/[/\\s]/.test(trimmedHost))){notifyError('Введите IP или доменное имя без протокола и пути');return}
     if(nodes.some(n=>n.id!==editing?.id&&(n.name.toLowerCase()===trimmedName.toLowerCase()||(n.host?.toLowerCase()===trimmedHost.toLowerCase()&&n.port===port)))){
      notifyError('Узел с таким именем или адресом уже существует');return
     }
     setPreview(true);return
    }
    setSubmitting(true)`)
 patch('        closeDialog()\n        await reloadNodes()\n        if (created.status', '        closeDialog()\n        if(!fromGroup)ui.open(created)\n        await reloadNodes()\n        if (created.status')
 patch('<div className="space-y-5 overflow-y-auto px-6 py-4">',`
    {<div className="fl-step">
     <strong>{preview?'2 из 2 · Проверка параметров':'1 из 2 · Параметры узла'}</strong>
     {!editing&&!preview&&<button type="button" onClick={()=>{setName('Вена '+(nodes.length+1));setHost('192.0.2.'+(nodes.length+1));setApiKey('demo-only');setCreateTransport('mtls')}}>Заполнить пример</button>}
    </div>}
    {preview&&<div className="fl-preview">
     <div className="nx-summary"><b>{name} · {nodeKind==='proxy'?'Прокси':'VPN'}</b>
       {editing&&editing.name!==name.trim()&&<p>Прежнее имя · {editing.name}</p>}
      {editing&&!editing.is_local&&(editing.host!==host||editing.port!==port)&&<p>Было · {editing.host}:{editing.port}</p>}
      {editing&&nodeKind==='vpn'&&<p>Имя в портале · {portalLabel.trim()||name.trim()}</p>}
      {nodeKind==='proxy'&&<p>Привязка · {proxyLinkSelectorOptions(nodes,syncGroups).find(opt=>opt.value===linkSelectorValue)?.label||nodes.find(n=>n.id===linkedVpnNodeIdFromSelectorValue(linkSelectorValue,proxyLinkSelectorOptions(nodes,syncGroups)))?.name||'нет'}</p>}
      <p>{editing?.is_local?'Локальный сервер':host+':'+port+' · '+(editing?.transport||createTransport).toUpperCase()}</p>
      {editing&&!editing.is_local&&<p>{apiKey?'Ключ будет заменён':'Ключ сохранится'}</p>}
      {editing&&<p>{impact([editing])}</p>}</div>
     <p>Имя и адрес проверены по списку узлов. Соединение с сервером в демо не выполняется.</p>
    </div>}
    <div hidden={preview} className="nx-fields space-y-5 overflow-y-auto px-6 py-4">`)
 patch('<Button type="submit" disabled={submitting}>',`{preview&&<Button type="button" variant="outline" onClick={()=>setPreview(false)}>Назад</Button>}
  <Button type="submit" disabled={submitting}>`)
 patch("'Сохранить'\n                ) : (","preview?'Сохранить':'Проверить'\n                ) : !preview?'Проверить':(")
 patch('gap-0 overflow-hidden p-0 sm:max-w-lg','nx-node gap-0 overflow-hidden p-0 sm:max-w-lg')
 patch('  const openCreate = () => {',`  useEffect(()=>{
    const add=()=>{setFromGroup(true);openCreate()}
    window.addEventListener("relay-add-node",add)
    return ()=>window.removeEventListener("relay-add-node",add)
  })
  const openCreate = () => {`)
 patch('const closeDialog = () => {',`const closeDialog = () => {
    if(fromGroup){
     setFromGroup(false);ui.setView('ha')
     window.dispatchEvent(new Event('relay-resume-group'))
    }`)
 patch("{editing ? 'Редактировать узел' : 'Добавить узел'}","{nodeKind==='proxy'?(editing?'Изменить прокси':'Добавить прокси'):(editing?'Изменить VPN-узел':'Добавить VPN-узел')}")
 patch("'1 из 2 · Параметры узла'","nodeKind==='proxy'?'1 из 2 · Параметры прокси':'1 из 2 · Параметры VPN'")
 patch('title="Переключить на SSH?"','title="Подключение по SSH"')
 patch('Узел: <strong>{sshDialogNode.name}</strong>','<strong>{sshDialogNode.name}</strong> · {sshDialogNode.host} → SSH')
 patch('Туннель к agent на 127.0.0.1 · порт узла','Демо · используйте только вымышленные данные')
 patch('className="max-w-xl"','className="fo-ssh max-w-xl"')
 patch(/>Passphrase</g,'>Пароль ключа<')
 patch(/-----BEGIN OPENSSH PRIVATE KEY-----/g,'Тестовый ключ для демо')
 patch(/Сервер работает с отпечатком [^`]+/g,'Тестовый отпечаток получен. Для подтверждения нажмите «Сохранить SSH».')
 patch(/Отпечаток SSH-сервера не совпадает\. Сервер предлагает [^`]+/,'Тестовый отпечаток изменился. Проверьте новое значение.')
 patch('Только флаг в панели','Проверьте сертификаты прокси')
 patch(/Панель начнёт ходить к proxy_agent[\s\S]*?provision’ит\./,'Панель подключится по HTTPS. Сертификаты на прокси нужно установить отдельно.')
 patch(/Перезапуск node agent/g,'Агент VPN перезапустится')
 patch('Будет сгенерирован сертификат, node agent перезапустится ~5–30 сек. Связь может кратковременно прерваться.','После выпуска сертификата связь панели с агентом может прерваться на 5–30 секунд.')
 patch('Подключение к proxy_agent','Агент прокси · порт по умолчанию 9101')
 patch('Подключение к node agent','Агент VPN · порт по умолчанию 9100')
 patch(/      if \(current === 'mtls'\) \{\s*warning\(\s*'SSH ходит[\s\S]*?\n      \}/,'')
 patch('<div className="grid gap-3 sm:grid-cols-[1fr_5.5rem]">\n            <div className="grid gap-1.5">\n              <Label htmlFor="ssh-host">',`{sshDialogNode&&nodeTransportId(sshDialogNode)==='mtls'&&<div className="fo-note">SSH использует HTTP внутри туннеля. Для смены режима агент должен поддерживать такой способ связи.</div>}
          <div className="grid gap-3 sm:grid-cols-[1fr_5.5rem]">
            <div className="grid gap-1.5">
              <Label htmlFor="ssh-host">`)
 patch(/Отпечаток ещё не подтверждён — панель не подключится к узлу, пока вы не подтвердите\s+отпечаток сервера\./,'Для демо нажмите «Получить отпечаток».')
 patch(/Сверьте с сервером: ssh-keygen -lf \/etc\/ssh\/ssh_host_ed25519_key.pub\. Если хост и\s+порт не меняются, поле можно оставить пустым\./,'В демо используется тестовый отпечаток. На сервере сверьте его перед подтверждением.')
 patch('Перезапустить node agent?', 'Перезапустить агент VPN?')
 patch('Инструкция proxy_agent','Инструкция для прокси')
 return s
}