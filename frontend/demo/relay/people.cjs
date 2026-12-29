module.exports=(name,s)=>{
 const swap=(from,to)=>{
  if(!s.includes(from))throw Error('Relay users: '+name+' missing '+from)
  s=s.replace(from,to)
 }
 const range=(from,to,replacement)=>{
  const a=s.indexOf(from),b=s.indexOf(to,a)
  if(a<0||b<0)throw Error('Relay users: '+name+' missing '+from+' or '+to)
  s=s.slice(0,a)+replacement+s.slice(b)
 }
 const lib=name==='UsersPage'?'../../demo/relay/people':'../../../demo/relay/people'
 if(name==='UsersPage'){
  swap('const [requestsCount, setRequestsCount] = useState(0)', `const [requestsCount, setRequestsCount] = useState(0)
  useEffect(()=>{void readPending('pending').then(setRequestsCount).catch(()=>{})},[requestsOpen])`)
  s="import {getRequestsCount as readPending} from '@/api/users'\n"+s
  swap('const [viewMode,', 'const [filtersShown,setFiltersShown]=useState(false)\n  const [viewMode,')
  swap('const performDeleteUser =','useDirectoryPosition(detailId)\n  const performDeleteUser =')
  range('<div className="space-y-4">\n      {tab ===', '<Tabs value={tab}',`<div className="ru-page">
   <div hidden={detailId!=null} className="ru-index">
   <DirectoryHead tab={tab} metrics={listMetrics} count={requestsCount} enabled={provisioningOn} onRequests={()=>setRequestsOpen(true)} onPresets={()=>setPresetsOpen(true)} onPause={()=>setCooldownOpen(true)} onExport={handleExportCsv} onCreate={()=>setCreateOpen(true)} found={filteredUsers.length} docs={DOCS.subscribers}/>
   `)
  range('{!loadFailed && (\n            <div className="grid grid-cols-2','{loadFailed ?', '')
  range('<div className="rounded-2xl border border-border/80 bg-card shadow-sm">','<div className="relative min-w-[12rem]',`<div className="ru-directory">
              <CardHeader className="ru-list-head">
                <div><div className="ru-search">
                  `)
  swap('<div className="flex items-center gap-1">\n                      <Select value={sortKey}',`<FilterSwitch active={filtersShown} onClick={()=>setFiltersShown(v=>!v)} filtered={filteredUsers.length} total={users.length}/>
                    <div className="ru-sort">
                      <Select value={sortKey}`)
  swap('className="ml-auto flex items-center gap-1"','className="ru-view"')
  range('<CardContent className="space-y-4 p-4 sm:p-5">','<UsersFilters',`<CardContent className="ru-body">
                <div className="ru-selection">
                  <div className="ru-select">
                    <div hidden={!filtersShown} className="ru-filters">
                      `)
  swap('Выбрать всех на странице ({pagedUserIds.length})','Все на странице ({pagedUserIds.length})')
  swap('<div className="ru-select">',`<div className="ru-select">
                    <span className="ru-count" role="status">Найдено {filteredUsers.length} из {users.length}{(search||filter!=='all'||stale!=null)&&<button onClick={()=>{setFilter('all');setStale(null);setSearch('')}}>Сбросить</button>}</span>`)
  swap("filter !== 'deleting' && (\n                  <UsersBulkBar","filter !== 'deleting' && (selectedIds.length>0 || notifyTaskId || backgroundTask?.task_type==='bulk_user_nodes') && (\n                  <UsersBulkBar")
  swap("cn('grid gap-3', gridColsClass", "cn('ru-cards grid gap-3', gridColsClass")
  range('<AppDialog\n        open={detailId != null}', '<UserCardView',`</div>
      {detailId!=null&&<div className="ru-profile"><Back onBack={requestCloseDetail}/>
          `)
  swap(') : null}\n      </AppDialog>', '</div>}')
  swap('onBack={closeDetail}','onBack={requestCloseDetail}')
 }
 if(name==='CreateUserDialog'){
  range('title={\n        approveRequest','icon={UsersIcon}',`title={approveRequest?'Одобрение заявки':'Новый абонент'}
      className="ru-wizard"
      description={<span className="ru-steps">{['Профиль','Доступ','Проверка'].map((label,i)=>{
        const n=['who','access','summary'].indexOf(step)
        return <span key={label} aria-current={i===n?'step':undefined} data-past={i<n}><b>{i<n?'✓':i+1}</b>{label}</span>
      })}</span>}
      `)
  swap('<Label>Узлы</Label>', '<Label>Узлы</Label>{!selectedNodeIds.length && <p className="text-xs text-muted-foreground">Чтобы продолжить, выберите хотя бы один узел.</p>}')
  swap('{node.name}</span>\n                          <span className="text-[10px]', '{node.name}</span>\n                          <span className="block text-xs')
  range("{header(\n              'Кто войдёт',",'<div className="flex items-center justify-between gap-3 rounded-xl', '')
  swap('Без новых конфигов (привязать существующие)','Привязать существующие конфигурации')
  swap('VPN на серверах не создаются — только смена владельца.','У выбранных конфигураций сменится владелец.')
  swap('Базовое имя конфигов','Имя конфигураций')
  swap('<div className="space-y-4">\n        {step ===', '<div className="ru-wizard-body space-y-4" key={step} ref={el=>{if(el&&el.parentElement.dataset.step!==step){el.parentElement.dataset.step=step;el.parentElement.scrollTop=0}}}>\n        {step ===')
  s=s.replace(/<Input\s+id="(createAccessUntil(?:Existing)?)"\s+type="date"[\s\S]*?\/>/g,'<RelayDate id="$1" value={accessUntil} onChange={setAccessUntil}/>')
  return "import RelayDate from '@/components/ui/DatePickerField'\n"+s
 }

 if(name==='UsersTable'){
  swap('className="max-h-[70dvh] overflow-auto rounded-xl border"','className="ru-table"')
  swap('key={user.id}', 'key={user.id} data-selected={selected} data-state-tone={state.tone}')
  range('<div className="flex items-center gap-2">\n                    <span className="font-medium">{user.username}', '</td>',`<button type="button" className="ru-identity" disabled={busy} onClick={()=>onOpen(user)}>
                   <Avatar user={user}/><span><strong>{user.username}</strong><small>{user.role==='admin'?'Администратор':user.telegram_id?'TG '+user.telegram_id:'ID '+user.id}</small></span>
                  </button>
                `)
  swap('<Badge variant={state.variant}>{state.label}</Badge>','<span className="ru-state">{state.label}</span>')
  range('{limit && limit > 0 ?', '</td>',`<div className="ru-usage"><span>{formatBytes(consumed)}{limit>0&&<small> / {formatBytes(limit)}</small>}</span>
                  {limit>0?<meter aria-label="Расход трафика" min={0} max={limit} value={Math.min(consumed,limit)}/>:<small>Без лимита</small>}</div>
                `)
  swap('<ExternalLink size={14} />\n                      Открыть','<ExternalLink size={15} />')
 }
 if(name==='SubscriberCard'){
  swap('relative flex h-full flex-col','ru-person relative flex h-full flex-col')
  swap('<CardTitle className=', '<Avatar user={user}/><CardTitle className=')
 }
 if(name==='UsersBulkBar')swap('flex flex-wrap items-center gap-2 rounded-md border bg-muted/30 p-2','ru-bulk flex flex-wrap items-center gap-2')
 if(name==='AppDialog')swap("'flex flex-col gap-0 overflow-hidden p-0'", "'ru-dialog flex flex-col gap-0 overflow-hidden p-0'")
 if(name==='usersListPrefs')return s.replace("raw as UsersViewMode) : 'cards'","raw as UsersViewMode) : 'table'")
 if(name==='UsersFilters')swap("'Не заходил: выбран'", "stale==='never'?'Не заходил ни разу':'Не заходил '+stale+' дн.'")
 return ['UsersPage','UsersTable','SubscriberCard'].includes(name)?"import {DirectoryHead,FilterSwitch,Avatar,Back,useDirectoryPosition} from '"+lib+"'\n"+s:s
}



