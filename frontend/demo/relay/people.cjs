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
  s="import {Dialog as ProfileDialog,DialogContent as ProfileContent,DialogTitle as ProfileTitle} from '@/components/ui/dialog'\n"+s
  swap('const closeDetail = useCallback(() => {',`const [popupId,setPopupId]=useState<number|null>(null)
  const closeDetail = useCallback(() => {
    cardDirtyRef.current=false
    if(popupId!=null){setPopupId(null);return}`)
  swap("void navigate('/users', { replace: true })\n  }, [navigate])","void navigate('/users', { replace: true })\n  }, [navigate,popupId])")
  range('const openDetail = useCallback(', 'const detailId = useMemo', 'const openDetail = setPopupId\n  ')
  swap('const detailId = useMemo', 'const pageId = useMemo')
  swap('useDirectoryPosition(detailId)', 'const detailId=pageId??popupId\n  useDirectoryPosition(pageId)')
  swap('hidden={detailId!=null}', 'hidden={pageId!=null}')
  swap('<div className="ru-profile"><Back onBack={requestCloseDetail}/>','<ProfileFrame modal={pageId==null} close={requestCloseDetail}>')
  swap('</div>}\n\n      <ConfirmDialogHost','</ProfileFrame>}\n\n      <ConfirmDialogHost')
  s+=`
function ProfileFrame({modal,close,children}){
 if(!modal)return <div className="ru-profile"><Back onBack={close}/>{children}</div>
 return <ProfileDialog open onOpenChange={v=>{if(!v)close()}}>
  <ProfileContent className="rp-modal" aria-describedby={undefined}>
   <ProfileTitle className="sr-only">Профиль абонента</ProfileTitle>
   <div className="rp-scroll"><div className="ru-profile">{children}</div></div>
  </ProfileContent>
 </ProfileDialog>
}`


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
  s="import {MoreHorizontal} from 'lucide-react'\nimport {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuItem} from '@/components/ui/dropdown-menu'\n"+s
  range('<CardHeader className=', '{user.traffic_limit_blocked ?', `<CardHeader className="rp-head">
         <Avatar user={user}/>
         <div className="rp-title">
           <div><button title={user.username} onClick={onOpen}>{user.username}</button>
           <button title="Копировать логин" aria-label={'Копировать '+user.username} onClick={copyName}><Copy size={13}/></button></div>
           <div data-state-tone={status.tone}><span className="ru-state">{status.label}</span>
           {user.role==='admin'&&<small>Админ</small>}
           {protocols.length>0&&<span className="rp-proto"><ProtocolBadge protocol={protocols[0]}/>{protocols.length>1&&<small>+{protocols.length-1}</small>}</span>}</div>
         </div>
         {showSelect&&<Checkbox checked={selected} onCheckedChange={v=>onSelectChange?.(v===true)} aria-label={'Выбрать '+user.username}/>}
         <div className="rp-alert">
         `)
  range('<div className="grid grid-cols-1 gap-x-4','{fields.note',`<div className="rp-data">
          {metaRows.filter(r=>!['base','tg','names'].includes(r.key)).map(r=><MetaLine key={r.key} row={r}/>)}
        </div>
        {(protocols.length>1||metaRows.some(r=>['base','tg','names'].includes(r.key)))&&<details className="rp-extra">
          <summary>Подробности</summary>{protocols.length>1&&<div className="flex flex-wrap gap-1 mb-2">{protocols.map(p=><ProtocolBadge key={p} protocol={p}/>)}</div>}
          <div className="rp-data">{metaRows.filter(r=>['base','tg','names'].includes(r.key)).map(r=><MetaLine key={r.key} row={r}/>)}</div>
        </details>}
        `)
  swap('{user.traffic_limit_bytes && user.traffic_limit_bytes > 0 ?', '<div className="rp-meter">{user.traffic_limit_bytes && user.traffic_limit_bytes > 0 ?')
  range('<div className="mt-auto flex flex-wrap gap-2 pt-1">','</CardContent>',`</div>
        <div className="rp-actions">
          <button onClick={onOpen} aria-label={'Открыть карточку '+user.username}>Открыть <ExternalLink size={14}/></button>
          {onCreateKey&&<button disabled={actionBusy} onClick={onCreateKey} aria-label={'Создать ключ для '+user.username}><KeyRound size={15}/>Ключ</button>}
          {(onRetryDelete||onResetTraffic||onDelete||(user.suspended_at?onResume:onSuspend))&&
          <DropdownMenu><DropdownMenuTrigger asChild><button disabled={actionBusy} aria-label={'Действия '+user.username}><MoreHorizontal size={18}/></button></DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {onRetryDelete?<DropdownMenuItem onSelect={()=>onRetryDelete()}>Повторить удаление</DropdownMenuItem>:<>
              {user.suspended_at?onResume&&<DropdownMenuItem onSelect={()=>onResume()}><Play/>Возобновить доступ</DropdownMenuItem>:onSuspend&&<DropdownMenuItem onSelect={()=>onSuspend()}><PauseCircle/>Приостановить доступ</DropdownMenuItem>}
              {onResetTraffic&&<DropdownMenuItem onSelect={()=>onResetTraffic()}><RotateCcw/>Сбросить трафик</DropdownMenuItem>}
              {onDelete&&<DropdownMenuItem className="text-destructive" onSelect={()=>onDelete()}><Trash2/>Удалить</DropdownMenuItem>}
            </>}
          </DropdownMenuContent></DropdownMenu>}
        </div>
      `)

 }
 if(name==='UsersBulkBar')swap('flex flex-wrap items-center gap-2 rounded-md border bg-muted/30 p-2','ru-bulk flex flex-wrap items-center gap-2')
 if(name==='AppDialog')swap("'flex flex-col gap-0 overflow-hidden p-0'", "'ru-dialog flex flex-col gap-0 overflow-hidden p-0'")
 if(name==='usersListPrefs')return s.replace("raw as UsersViewMode) : 'cards'","raw as UsersViewMode) : 'table'")
 if(name==='UsersFilters')swap("'Не заходил: выбран'", "stale==='never'?'Не заходил ни разу':'Не заходил '+stale+' дн.'")
 return ['UsersPage','UsersTable','SubscriberCard'].includes(name)?"import {DirectoryHead,FilterSwitch,Avatar,Back,useDirectoryPosition} from '"+lib+"'\n"+s:s
}





