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
 if(name==='BulkUsersActionDialog'){
  swap("setAction('extend')", "setAction('extend');setDays('30')")
  swap('const limitParse =', `const badDays = action==='extend' && (!/^[0-9]+$/.test(days)||Number(days)<1||Number(days)>3650)
  const limitParse =`)
  swap('base.days = Number.parseInt(days, 10) || 30','base.days = Number(days)')
  swap('base.confirm_count = targetIds.length',`base.confirm_count = targetIds.length
      base.relay_delete_versions = Object.fromEntries(chosen.map(u=>[u.id,u.relay_delete?.signature]))`)
  swap('result !== null || deletePhrase.trim()', 'result !== null || chosen.some(u=>!u.relay_delete) || deletePhrase.trim()')
  swap('if (targetIds.length === 0 || limitInvalid || deleteBlocked)', 'if (badDays || submitting || result || targetIds.length === 0 || limitInvalid || deleteBlocked)')
  swap('min={1}', 'min={1} max={3650} aria-invalid={badDays} aria-describedby="bulk-days-note"')
  swap('<p className="text-xs text-muted-foreground">Бессрочные абоненты останутся бессрочными.</p>',
   `<p id="bulk-days-note" className={badDays?'text-xs text-destructive':'text-xs text-muted-foreground'}>
     {badDays?'Введите целое число от 1 до 3650.':'Бессрочные абоненты останутся бессрочными.'}
    </p>`)
  swap('<div className="space-y-1.5">', '{!result && <fieldset className="space-y-4 min-w-0" disabled={submitting}><div className="space-y-1.5">')
  swap('{result && (','</fieldset>} {result && (')
  swap('{result.notified && result.notify_task_id && (','{result.notified > 0 && result.notify_task_id && (')
  swap('<Label htmlFor="bulkDeletePhrase">', `<div className="max-h-32 overflow-auto divide-y text-sm">
             {chosen.map(u=><div key={u.id} className="py-1 break-words">
               <strong>{u.username}</strong> · {u.id===1?'Собственную запись удалить нельзя':
                 !u.relay_delete?'Состав плана неизвестен. Обновите список.':!u.relay_config_count?'Нет конфигов':
                 [u.relay_delete.remove&&'Удалить по плану · '+u.relay_delete.remove,
                  u.relay_delete.transfer&&'Передать вам и заблокировать · '+u.relay_delete.transfer].filter(Boolean).join(' / ')}
             </div>)}
           </div>
           <Label htmlFor="bulkDeletePhrase">`)
  swap('<div className="flex justify-end gap-2">', `{result ? <div className="flex flex-wrap justify-end gap-2">
          {!!result.failed.length && <Button variant="outline" type="button" onClick={()=>{
            const failedIds=new Set(result.failed.map(f=>f.user_id))
            setChosen(chosen.filter(u=>failedIds.has(u.id)))
            setResult(null)
            setDeletePhrase('')
          }}>Только с ошибками · {result.failed.length}</Button>}
          <Button type="button" onClick={()=>onOpenChange(false)}>Готово</Button>
        </div> : <div className="flex justify-end gap-2">`)
  swap('disabled={submitting || targetIds.length === 0', 'disabled={submitting || badDays || targetIds.length === 0')
  swap('</div>\n        {targetIds.length === 0', '</div>}\n        {targetIds.length === 0')
 }
 if(name==='SubscriptionPage'){
  swap("className={embedded ? 'space-y-4' : 'space-y-6'}",'className="rl-portal"')
  swap('const [linkTtlDays,','const [savedDays,remember]=useState(30)\n  const [linkTtlDays,')
  swap('setLinkTtlDays(settings.portal_link_ttl_days)','remember(settings.portal_link_ttl_days);setLinkTtlDays(settings.portal_link_ttl_days)')
  swap('setLinkTtlDays(updated.portal_link_ttl_days)','remember(updated.portal_link_ttl_days);setLinkTtlDays(updated.portal_link_ttl_days)')
  range('<Card className="shadow-sm">','{portalError ?',`<section className="rl-site">
          <div className="rl-heading"><h2><Globe/>Клиентский портал</h2>
          {portalStatus&&<span className="rl-status" data-on={portalStatus.portal_ready}>{portalStatus.portal_ready?'Готов':'Нужна настройка'}</span>}</div>
          `)
  range('<div className="grid gap-3 sm:grid-cols-2">','{linkTtlError ?',`<div className="rl-pair">
             <div><h3>Адрес портала</h3><strong>{portalStatus.portal_domain||'Домен не задан'}</strong>
             <p>{portalAccessUrl||'Адрес не настроен'}{portalStatus.active_publish_mode?' · '+portalStatus.active_publish_mode:''}</p>
             <div className="rl-buttons"><Link to="/settings/vpn_network"><Settings2/>Настроить домен</Link><Link to="/users"><Users/>К абонентам</Link></div></div>
             <div><Label htmlFor="portal-link-ttl">Срок действия ссылки на профиль</Label>
             <p>0 дней — без ограничения. Личная ссылка абонента постоянная.</p>
             <div className="rl-buttons"><Input id="portal-link-ttl" type="number" min={0} max={3650} value={linkTtlDays} disabled={!linkTtlLoaded||linkTtlSaving}
             onChange={e=>setLinkTtlDays(e.target.value===''?'':Number(e.target.value))}/><span>дней</span>
             <Button disabled={!linkTtlLoaded||linkTtlSaving||savedDays===linkTtlDays||!Number.isInteger(linkTtlDays)||linkTtlDays<0||linkTtlDays>3650} onClick={()=>void saveLinkTtl()}>{linkTtlSaving?'Сохранение…':'Сохранить'}</Button></div>
             {(linkTtlDays===''||!Number.isInteger(linkTtlDays)||linkTtlDays<0||linkTtlDays>3650)&&<p role="alert">Введите целое число от 0 до 3650.</p>}</div>
            </div>
            `)
  range('<div className="flex flex-wrap gap-2">\n                  <Button asChild','{unlockCodesLoading ?',`{portalStatus.dns_hint&&<p>{portalStatus.dns_hint}</p>}
              </>) : null}
        </section>)}
      {unlockCodesEnabled && availableUnlockProtocols.length > 0 && (
        <section className="rl-keys">
          <div className="rl-heading"><h2><KeyRound/>Ключи продления <small>{unlockCodes.length}</small></h2>
          <Button onClick={()=>setUnlockCreateOpen(true)}>Создать ключ</Button></div>
          <p>Один клиент может активировать ключ на каждом узле только один раз.</p>
          `)
  range('<div className="space-y-2">\n                {unlockCodes.map', '              </div>\n            )}\n          </CardContent>\n        </Card>', `<div className="rl-list">
             {unlockCodes.map(c=>{
               const count=unlockCodeRedeemedCount(c), exhausted=isUnlockCodeExhausted(c), status=unlockCodeStatusLabel(c)||'Активен'
               const owner=c.target_user_id?(c.target_user_name||'ID '+c.target_user_id):c.allowed_client_names?.join(', ')||'Любой клиент'
               return <div key={c.id} className="rl-row">
                <details><summary>
                 <span><b>{c.code}</b><small>{owner}</small></span>
                 <span>{c.grant_days} дн.<small>{c.mode==='multi'?'Многоразовый':'Одноразовый'}</small></span>
                 <span>{count} / {c.max_redemptions}<small>Активации</small></span>
                 <span className="rl-status" data-on={!exhausted&&!c.revoked_at}>{status}</span>
                </summary>
                <div className="rl-more"><p>{c.protocols.map(protocolLabel).join(' · ')||'Все протоколы'}</p><p>Создан {formatDateTime(c.created_at)} · {c.code_expires_at?'Истекает '+formatDateTime(c.code_expires_at):'Без срока действия'}</p>
                {c.revoked_at&&<p>Отозван {formatDateTime(c.revoked_at)}</p>}
                {c.redemptions?.map(r=><p key={r.id}>{[r.client_name,r.node_name,r.redeemed_at&&formatDateTime(r.redeemed_at)].filter(Boolean).join(' · ')}</p>)}</div></details>
                <div className="rl-actions">
                 {!c.revoked_at&&!exhausted&&<button title="Копировать" aria-label={'Копировать '+c.code} onClick={()=>void copyCode(c.code)}><Copy/></button>}
                 <button title="Отозвать" aria-label={'Отозвать '+c.code} disabled={!!c.revoked_at||unlockCodesBusyId===c.id} onClick={()=>confirmRevokeUnlockCode(c)}><Trash2/></button>
                </div></div>
             })}
`)
  swap('              </div>\n            )}\n          </CardContent>\n        </Card>','              </div>\n            )}\n        </section>')
 }

 if(name==='UserStatsSection'){
  swap('const [reloadKey,', 'const [period,setPeriod]=useState(30)\n  const [picked,pick]=useState(null)\n  const [reloadKey,')
  swap('const rows = stats.rows','const rows = stats.rows.map(r=>({...r,period_bytes:period===30?r.period_bytes:(r.daily??[]).slice(-period).reduce((a,p)=>a+p.bytes,0)}))')
  range('  return (\n    <div className="space-y-3">\n      <UserSection\n        icon={BarChart3}', '      <UserSection\n        icon={Database}',`
  const series=dailyPoints.slice(-period)
  const total=series.reduce((s,p)=>s+p.bytes,0)
  const max=Math.max(1,...series.map(p=>p.bytes))
  const focus=series.find(p=>p.date===picked)??series.at(-1)
  const day=d=>d.slice(8,10)+'.'+d.slice(5,7)
  const down=rows.reduce((s,r)=>s+(period===30?r.period_sent:(r.daily??[]).slice(-period).reduce((a,p)=>a+p.sent,0)),0)
  return (
    <div className="rp-stats">
      <section className="rp-plot">
       <div className="rp-plot-head"><h3>Трафик по дням</h3>
        <div role="group" aria-label="Период графика">{[7,14,30].map(n=><button key={n} aria-pressed={period===n} onClick={()=>{setPeriod(n);pick(null)}}>{n} дн.</button>)}</div>
       </div>
       {series.length&&total>0?<><div className="rp-numbers">
         <strong>{formatBytes(total)}</strong><span>Скачано <b>{formatBytes(down)}</b></span><span>Отдано <b>{formatBytes(total-down)}</b></span>
       </div>
       <div className="rp-marker" aria-live="polite"><span>Пик · {formatBytes(max)}</span>{day(focus.date)} · {formatBytes(focus.bytes)}</div>
       <div className="rp-bars" key={period}>{series.map(p=><button key={p.date} aria-label={day(p.date)+' · '+formatBytes(p.bytes)} aria-pressed={focus===p} onPointerEnter={()=>pick(p.date)} onFocus={()=>pick(p.date)} onClick={()=>pick(p.date)}>
        <span style={{height:Math.max(1,p.bytes/max*100)+'%'}}/></button>)}</div>
       <div className="rp-axis">{[...new Set([0,Math.floor(series.length/3),Math.floor(2*series.length/3),series.length-1])].map(i=><span key={i}>{day(series[i].date)}</span>)}</div></>:<p className="py-6 text-sm text-muted-foreground">За выбранный период трафика нет</p>}
       <div className="rp-last">{lastSeen?'Последнее подключение · '+formatDateTime(lastSeen):'Ещё не подключался'}<span>Сессий за 30 дней · {totals.sessions}</span></div>
      </section>
`)
  swap('Трафик 30 дн.', 'За {period} дн.')
  swap('>Сессий</TableHead>', '>Сессии · 30 дн.</TableHead>')
 }
 if(name==='UserAccessSection'){
  swap('const { user, configs, suggested } = card','const { user, configs, suggested } = card\n  const nameLimit = user.config_quota>0 ? Math.min(20,user.config_quota) : 20')
  swap('{draftIndexes.length} / 20','{draftIndexes.length} / {nameLimit}')
  swap('draftIndexes.length >= 20','draftIndexes.length >= nameLimit')
  swap('До 20 имён. Имя действует на всех узлах абонента.','Каждое имя действует на всех выбранных узлах и протоколах.')
  swap('grid gap-1 sm:grid-cols-2','grid gap-1 sm:grid-cols-3')
 }
 if(name==='UserCard'){
  s="import {Diagnosis} from 'relay-care'\n"+s
  swap('{user.username}</h3>', '{user.username}</h3><Diagnosis owner={user.id}/>')
  swap('конфигов: {configCount}', 'протоколов: {user.desired_protocols?.length??0}</span><span aria-hidden>·</span><span>выдано: {card.configs.reduce((n,g)=>n+g.nodes.length,0)}')
  swap('label="Конфиги"', 'label="Имена конфигов"')
 }
 if(name==='UserConfigsSection'){
  swap('card.configs.reduce((total, group) => total + group.nodes.length, 0)', 'new Set(card.configs.flatMap(g=>g.nodes.map(n=>n.node_id))).size')
  swap('узлов: {group.nodes.length}', 'выдано: {group.nodes.length}')
  swap("['узел', 'узла', 'узлов'])}", "['узел', 'узла', 'узлов'])} · {new Set(card.configs.flatMap(g=>g.nodes.map(n=>n.vpn_type))).size} прот.")
 }
 if(name==='UserConfigsSection')swap('flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2','rp-node flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2')
 if(name==='UserTrafficSection'){
  swap('<div className="space-y-4">','<div className="rp-traffic">')
  swap('description="Общий лимит на все конфиги. По умолчанию без ограничений."', 'description={limitBytes==null?"Без ограничений":consumedBytes>limitBytes?"Лимит превышен":"Осталось "+formatBytes(limitBytes-consumedBytes)+" из "+formatBytes(limitBytes)}')
  range('<div className="flex flex-wrap items-end justify-between gap-3">','{user.traffic_limit_blocked && (','{user.traffic_counter_reset_at&&<p className="text-xs text-muted-foreground">Счётчик с {formatDate(user.traffic_counter_reset_at)}</p>}')
 }
 if(name==='UserAccountSection'){
  swap('<div className="space-y-3">','<div className="rp-layout rp-account">')
  swap('Доступ абонента к админ-панели — не влияет на конфиги и Telegram.','Доступ к VPN и Telegram не изменится.')
  swap('Внутренняя заметка администратора — видна только в панели.','Видна только администраторам панели.')
  swap('<div className="space-y-3">','<div className="rp-edit">')
  range('<div className="flex items-center justify-between gap-3 rounded-lg border','<Switch',`<div className="rp-allow">
            <Label htmlFor="accountPanelLogin">Разрешить вход</Label>
            `)
  swap('space-y-1.5 rounded-lg border bg-muted/20 px-3 py-2.5','rp-password')
  swap('Сброс пароля','Новый пароль')
  swap('Новый пароль (минимум 4 символа)','Минимум 4 символа')
  swap('Оставьте пустым, чтобы не менять пароль','Оставьте пустым, чтобы сохранить текущий пароль.')
  swap('rounded-lg border border-dashed bg-muted/10 px-3 py-2.5 text-xs text-muted-foreground','rp-off text-xs text-muted-foreground')
  swap('Вход в панель выключен — пароль не нужен. Включите вход, чтобы задать новый.','Чтобы изменить пароль, разрешите вход в панель.')
  swap('<div className="space-y-2">\n          <textarea','<div className="rp-edit">\n          <textarea aria-label="Заметка администратора"')
  swap('Например: оплатил до 1 декабря, VIP…','Добавьте заметку об абоненте…')
  swap('До 2000 символов','{note.length} / 2000')
  swap('onClick={handleSaveNote}', 'disabled={note.trim()===(user.note??"").trim()} onClick={handleSaveNote}')
  swap('Сохранить заметку','Сохранить')
 }

 if(name==='UserRightsSection')swap('<div className="space-y-4">','<div className="rp-layout rp-rights">')
 if(name==='UserAccessControlSection'){
  swap('<div className="space-y-4">','<div className="rp-layout rp-access">')
  swap('Создать ключ продления для абонента и отправить в Telegram, если он привязан.','Ключ можно отправить в привязанный Telegram.')
  swap('Постоянная ссылка со всеми профилями абонента: открывается на устройстве без входа в панель, оттуда можно скачать нужный файл.','Ссылка для скачивания профилей без входа в панель.')
  swap('<div className="space-y-3">\n          {url ?', '<div className="rp-link">\n          {url ?')
  range(') : (\n            <p className="text-xs text-muted-foreground">\n              Ссылка создаётся','<div className="flex flex-wrap gap-2">',') : null}')
  swap('Отозвать ссылку или выпустить новую для всех абонентов можно на вкладке «Портал и коды».','Управление ссылками всех абонентов — в «Портал и коды».')
 }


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
  s="import {useLocation as useAccountLocation} from 'react-router-dom'; import {Dialog as ProfileDialog,DialogContent as ProfileContent,DialogTitle as ProfileTitle} from '@/components/ui/dialog'\n"+s
  swap('const closeDetail = useCallback(() => {',`const returnAccount=useAccountLocation().state?.relayAccount
  const [popupId,setPopupId]=useState<number|null>(returnAccount??null)
  const closeDetail = useCallback(() => {
    cardDirtyRef.current=false
    if(popupId!=null){if(returnAccount){navigate(-1);return}setPopupId(null);return}`)
  swap("void navigate('/users', { replace: true })\n  }, [navigate])","void navigate('/users', { replace: true })\n  }, [navigate,popupId,returnAccount])")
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
                   <Avatar user={user}/><span><strong>{user.username}</strong><small>{user.role==='admin'?'Администратор':user.plan_protocols?.length>1?user.plan_protocols.map(p=>({openvpn:'OpenVPN',wireguard:'WG',amneziawg2:'AWG 2.0'}[p]||p)).join(' · '):user.telegram_id?'TG '+user.telegram_id:'ID '+user.id}</small></span>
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
