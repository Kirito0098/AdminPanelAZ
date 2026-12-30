// Preserve the production form, dialogs and node guards. Only the demo uses this layout.
module.exports=s=>{
 const cut=(a,b,t)=>{
  const i=s.indexOf(a),j=s.indexOf(b,i)
  if(i<0||j<0)throw Error('AntiZapret layout changed: '+a)
  s=s.slice(0,i)+t+s.slice(j)
 }
 s=s.replace('activeNode, loading: nodeLoading','activeNode, activeNodeHa, syncGroups, loading: nodeLoading').replace('          setNeedsApply(false);','          setNeedsApply(Boolean(data.needs_apply));')
 .replace('Служба antizapret перезапущена — правила iptables/WARP применены','Демо · смоделирован перезапуск службы AntiZapret')
 .replace('const sections = useMemo(() => groupSchema(schema), [schema]);',`
  const group=syncGroups.find(g=>g.primary_node_id===loadedNodeId||g.replica_node_ids.includes(loadedNodeId))
  const ha=group??(!formStale?activeNodeHa:null)
  const groupName=group?.name??ha?.group_name
  const primary=ha?.primary_node_name??(ha?.primary_node_id===loadedNodeId?nodeName:null)
  const replicas=group?.replica_node_names??[]
  const scope=groupName?'HA-группа «'+groupName+'»':'Узел «'+nodeName+'»'
  const syncHint=ha?.sync_mode==='auto'?'Автосинхронизация включена':'Ручная синхронизация'
  const [panel,setPanel]=useState(0)
  const [query,setQuery]=useState('')
  const term=query.trim().toLowerCase()
  const groups=[
   ['Трафик','Маршрутизация трафика','Другие параметры'],
   ['Защита','Безопасность сервера','AdBlock','Очистка списков'],
   ['Подключение','Адреса подключения','Резервные порты','Подсети клиентов'],
   ['Cloudflare WARP','Cloudflare WARP']
  ]
  const sections=groupSchema(schema).map(section=>({
   ...section,fields:section.fields.filter(f=>[section.title,section.title==="Другие параметры"?"Хостинги и CDN":"",f.title,f.env,f.key,f.param_label,f.description].join(' ').toLowerCase().includes(term))
  })).filter(z=>z.fields.length)
  const visible=term?sections.map(x=>x.title):groups[panel].slice(1)
  const describe=(k,v)=>{
   const f=schema.find(x=>x.key===k)
   return f?.type==='flag'?(v==='y'?'Вкл':'Выкл'):f?.options?.find(o=>o.value===v)?.label||v||'Авто'
  }
  `).replace('    if (!section) return null;',`    if (!section) return null;
    if(title==='Другие параметры')section={...section,title:'Хостинги и CDN',description:'Разработчик AntiZapret-VPN больше не поддерживает встроенные списки.',icon:Globe}`).replace('const section = sectionsByTitle','let section = sectionsByTitle')
 cut('          <div className="relative overflow-hidden rounded-2xl','          {formStale &&',`

          <div className="az-head">
            <div><h1>AntiZapret <span>{schema.length} параметров</span></h1>
             <div className="az-summary"><span>Управление <a href="https://github.com/GubernievS/AntiZapret-VPN" target="_blank" rel="noopener noreferrer" title="Открыть GubernievS/AntiZapret-VPN на GitHub">AntiZapret-VPN <AzExternal size={13}/></a> · {scope}</span><span className="az-active"><AzToggle size={15}/>Активных опций · {enabledFlags}</span></div>
             {ha&&<div className="az-members"><span>Основной · <b>{primary||'не определён'}</b></span>
              {replicas.length>0&&<span title={replicas.join(', ')}>{replicas.length===1?'Реплика · '+replicas[0]:'Реплик · '+replicas.length}</span>}
              <Link to="/nodes?tab=ha">{syncHint}<AzExternal size={13}/></Link>
             </div>}
            </div>
            <div className="az-tools">
              <Link to="/dns"><Globe size={15}/>DNS</Link>
              <a href={DOCS.antizapretConfig} target="_blank" rel="noreferrer"><AzBook size={15}/>Инструкция</a>
              <Button variant="outline" onClick={handleRefresh} disabled={saving||applying||haReplicaReadonly}><RefreshCw size={15}/>Перечитать настройки</Button>
            </div>
          </div>
          {loadedNodeId!=null&&<AzUpdates key={"updates-"+loadedNodeId} id={loadedNodeId} name={ha?scope+" · "+nodeName:nodeName} disabled={controlsDisabled} blocked={dirty||needsApply}/>}
          <div className="az-bar">
           <div className="az-nav">{groups.map(([name,...titles],i)=>{
            const Icon=[AzRoute,AzShield,AzCable,AzCloud][i]
            return <button key={name} aria-pressed={!term&&panel===i} onClick={()=>{setPanel(i);setQuery('')}}><Icon size={15}/>{name}
             {sections.some(x=>titles.includes(x.title)&&x.fields.some(f=>dirtySet.has(f.key)))&&<span> •</span>}</button>})}</div>
           <label className="az-search"><AzSearch size={16}/><input type="search" aria-label="Поиск параметров" placeholder="Поиск по всем параметрам" value={query} onChange={e=>setQuery(e.target.value)}/></label>
          </div>
          {term&&<div className="az-results">Найдено параметров — {sections.reduce((n,x)=>n+x.fields.length,0)} <button onClick={()=>setQuery('')}>Очистить поиск</button></div>}
`)
 cut('              <p className="w-full text-sm sm:min-w-0','                {dirty ? (\n                  <Button',`
              {dirty?<details className="az-review"><summary>Изменения ({dirtyKeys.length}) · {scope}</summary>
              {dirtyKeys.map(k=><p key={k}><b>{schema.find(x=>x.key===k)?.title||k}</b> {describe(k,saved[k])} → {describe(k,draft[k])}</p>)}
              </details>:<p className="text-sm">{scope} · осталось применить настройки</p>}
              <div className="flex gap-2">
                {dirty&&<Button size="sm" variant="outline" disabled={controlsDisabled} onClick={resetDraft}>Сбросить</Button>}
`)
 cut('          <div className="grid gap-5 lg:grid-cols-2','        </>\n      )}',`
          {term&&!visible.length&&<p role="status">Ничего не найдено.</p>}
          <div key={term?'search':'panel-'+panel} className={'az-grid '+(term?'az-filtered ':'')+(visible.length===1?'az-single':'')}>
            {visible.map(title=><div key={title} className={title==='Cloudflare WARP'?'az-warp':title==='Адреса подключения'?'az-address':''}>{renderSection(title)}</div>)}
          </div>
`)
 return 'import AzUpdates from "relay-az-updates";import {ArrowUpRight as AzExternal, BookOpen as AzBook, Route as AzRoute, Shield as AzShield, Cable as AzCable, Cloud as AzCloud, Search as AzSearch, ToggleRight as AzToggle} from "lucide-react";'+s
 .replace('sticky top-14','az-save sticky top-14')
 .replace('Применить конфигурацию AntiZapret?', 'Применить настройки AntiZapret-VPN?')
 .replace('description="Панель применит конфигурацию на активном узле. Это может занять несколько минут и перезагрузить правила маршрутизации."','description={<>{scope}. {ha&&<>Основной узел — {primary}. {syncHint}. </>} В демо изменения действуют до перезагрузки страницы.</>}')
 .replace('confirmLabel="Применить на узле"\n        destructive','confirmLabel="Применить на узле"')
 .replace('                    Применить на узле','                    {ha?"Применить настройки":"Применить на узле"}')
 .replace('confirmLabel="Применить на узле"','confirmLabel={ha?"Применить настройки":"Применить на узле"}')
 .replaceAll('«Применить на узле»','применения настроек')
 .replace('Панель на 443','Риск потери доступа к панели')
}



